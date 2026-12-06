"""手写字形库扫描。

用户要求：
1. 素材数量**不写死**：每次初始化都重新扫盘，代码里不出现 68/58/65/63 这类常量。
2. 字母集合也**不写死**：可用字母由磁盘上真实存在的目录决定（现在有 A~F，未来加 G 也不用改代码）。
3. E、F 是"以防万一"的兜底：只有当 answer.json 里真的出现 E/F 答案时才算"必需"，
   才必须存在；卷子里没有 E/F 时，这两个目录缺失也不报错、不影响 A~D 的产出。

识别规则（严格区分大小写）：
  目录名必须恰好是单个大写字母（A、B、…、Z）
  文件名必须恰好是 <该字母>_<数字>.png，例如 A_1.png、A_07.png
  _contact.png、meta.json、a_1.png（小写）一律不计入
"""
from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass, field

LETTER_RE = re.compile(r"^[A-Z]$")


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
                  if LETTER_RE.match(n) and os.path.isdir(os.path.join(root, n)))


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
        raise GlyphError(f"{os.path.abspath(root)} 下没有任何单个大写字母的目录（A/、B/ …）")

    # 需要检查存在性的字母：显式要求 ∪ 磁盘上已有的（磁盘上已有的就顺手扫掉，便于报告数量）
    for letter in all_dirs:
        d = os.path.join(root, letter)
        pattern = re.compile(rf"^{letter}_(\d+)\.png$")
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
            if not os.path.isdir(os.path.join(root, letter)):
                problems.append(f"答案里用到了 {letter}，但缺少目录 {os.path.join(root, letter)}")
            elif letter in pool.empty_dirs:
                problems.append(
                    f"答案里用到了 {letter}，但 {os.path.join(root, letter)} 里没有符合 "
                    f"{letter}_<数字>.png 的图片")
    if problems:
        raise GlyphError("字形库扫描失败：\n  " + "\n  ".join(problems))

    if not pool.files:
        raise GlyphError(f"{os.path.abspath(root)} 下所有字母目录里都没有可用图片")
    return pool
