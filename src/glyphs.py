"""手写字形库扫描。

用户要求：
1. 素材数量**不写死**：每次初始化都重新扫盘，代码里不出现 68/58/65/63 这类常量。
2. 字母集合也**不写死**：可用字母由磁盘上真实存在的目录决定（现在有 A~F，未来加 G 也不用改代码）。
3. E、F 是"以防万一"的兜底：只有当 answer.json 里真的出现 E/F 答案时才算"必需"，
   才必须存在；卷子里没有 E/F 时，这两个目录缺失也不报错、不影响 A~D 的产出。

识别规则（严格区分大小写）：
  目录名是"字符的编码"（见 dir_name_for）：A~Z 原样，其它字符 x<十六进制>
  —— 这样 Windows 上小写 a 不会覆盖大写 A
  文件名必须恰好是 <该字母>_<数字>.png，例如 A_1.png、A_07.png
  _contact.png、meta.json、a_1.png（小写）一律不计入
"""
from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass, field

# 字符目录名：**任意单个字符**（大写/小写/数字/希腊/中文都行），
# 只排除文件系统不能用以及我们自己的辅助目录（_contact.png 前缀的 _ 目录等）。
# 这里不做任何字符白名单 —— 有没有可用字形，由"目录里有没有 <字符>_N.png"决定。
LETTER_RE = re.compile(r"^[^\s/\\:*?\"<>|._]$")


def dir_name_for(ch: str) -> str:
    """字符 → 磁盘目录名。

    为什么要编码：Windows 文件系统**不区分大小写**，用户的小写 'a' 会和内置的 'A'
    落到同一个目录，导入时直接把内置 68 张 A 覆盖掉（真机实测踩到：贴图时报
    "字形库 .../A 是空的"）。所以只把 A~Z 保留原样（与仓库内置 A/、B/… 目录一致），
    其余一律编码成 x<4位十六进制>：跨平台结果一致，也不会再有任何大小写冲突。
    """
    if len(ch) == 1 and "A" <= ch <= "Z":
        return ch
    return "x%04X" % ord(ch)


def char_from_dir(name: str) -> str | None:
    """磁盘目录名 → 字符。不认识就返回 None（不猜）。"""
    if len(name) == 1 and "A" <= name <= "Z":
        return name
    if len(name) == 5 and name[0] == "x":
        try:
            return chr(int(name[1:], 16))
        except ValueError:
            return None
    # 兼容早期版本直接拿小写/汉字/数字当目录名的用户字形
    if len(name) == 1 and not ("A" <= name <= "Z"):
        return name
    return None


class GlyphError(Exception):
    pass


@dataclass
class GlyphPool:
    root: str
    # files['A'] = ["…/Answer/A/A_1.png", …] 已按编号升序
    files: dict[str, list[str]] = field(default_factory=dict)
    # 磁盘上存在但目录为空/命名不对的字母（仅用于报告）
    empty_dirs: set[str] = field(default_factory=set)
    required: set[str] = field(default_factory=set)

    def count(self, letter: str) -> int:
        return len(self.files.get(letter, ()))

    def letters(self) -> list[str]:
        """磁盘上真实可用的字母（已排序）。"""
        return sorted(self.files)

    def counts(self) -> dict[str, int]:
        return {L: self.count(L) for L in self.letters()}

    def pick(self, letter: str, rng: random.Random) -> str:
        """答案 A → 在 1~A 之间取随机整数 n → 用 A_n.png。"""
        pool = self.files.get(letter) or []
        if not pool:
            raise GlyphError(f"字形库 {self.root}/{letter} 里没有 {letter}_<数字>.png")
        n = rng.randint(1, len(pool))
        return pool[n - 1]  # 已按编号升序，第 n 个就是 <letter>_<n>.png


def available_letters(root: str) -> list[str]:
    """只列目录名，不读文件——用于"哪些字母在磁盘上"的快速判断。"""
    if not os.path.isdir(root):
        return []
    return sorted(n for n in os.listdir(root)
                  if char_from_dir(n) is not None and os.path.isdir(os.path.join(root, n)))


def looks_like_letter_dir(name: str) -> bool:
    """目录名是否算"一个字符的字形夹"。任意单字符都算，不做白名单。"""
    return bool(LETTER_RE.match(name)) and len(name) == 1


def scan(root: str = "Answer", required: set[str] | None = None) -> GlyphPool:
    """扫描字形库。

    required: 本次答案真正引用到的字母集合。
      - 传入时，只有这些字母缺失才算错误（兜底字母没用到就不计较）。
      - 传 None 时按"磁盘上有哪些就扫哪些"，不做缺失判断。
    每次调用都重新扫盘，不缓存、不沿用旧值。
    """
    if not os.path.isdir(root):
        raise GlyphError(f"字形库目录不存在: {os.path.abspath(root)}")

    pool = GlyphPool(root=root, required=set(required or ()))
    all_dirs = available_letters(root)
    if not all_dirs:
        raise GlyphError(f"{os.path.abspath(root)} 下没有任何单个字符的目录（如 A/、G/、7/、中/）")

    # 需要检查存在性的字母：显式要求 ∪ 磁盘上已有的（磁盘上已有的就顺手扫掉，便于报告数量）
    for dirname in all_dirs:
        letter = char_from_dir(dirname)
        if letter is None:
            continue
        d = os.path.join(root, dirname)
        pattern = re.compile(rf"^{re.escape(letter)}_(\d+)\.png$")
        found: list[tuple[int, str]] = []
        for name in os.listdir(d):
            m = pattern.match(name)          # 严格匹配：大写字母 + 下划线 + 数字 + .png
            if m and os.path.isfile(os.path.join(d, name)):
                found.append((int(m.group(1)), os.path.join(d, name)))
        found.sort(key=lambda t: t[0])
        if found:
            pool.files[letter] = [p for _, p in found]
        else:
            pool.empty_dirs.add(letter)

    problems: list[str] = []
    if required:
        for letter in sorted(required):
            dd = os.path.join(root, dir_name_for(letter))
            if not os.path.isdir(dd):
                problems.append(f"答案里用到了 {letter}，但缺少目录 {dd}")
            elif letter in pool.empty_dirs:
                problems.append(
                    f"答案里用到了 {letter}，但 {dd} 里没有符合 "
                    f"{letter}_<数字>.png 的图片")
    if problems:
        raise GlyphError("字形库扫描失败：\n  " + "\n  ".join(problems))

    if not pool.files:
        raise GlyphError(f"{os.path.abspath(root)} 下所有字母目录里都没有可用图片")
    return pool
