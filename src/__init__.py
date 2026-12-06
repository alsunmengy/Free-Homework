"""作业自动填答工具 —— 包初始化。

模块分工（一个模块只做一件事）：
  config     读配置、取 key（只从环境变量 / .env）、运行时算提示词哈希
  glyphs     运行时光盘扫描 Answer/A~D，随机取一个字母图
  pdf_layout 从 PDF 文本层取题号坐标
  llm        唯一会发 HTTP 请求的模块（只被 generate_answers 用一次）
  answers    answer.json 的结构与语义
  compose    旋转/缩放/贴图（纯脚本，零模型调用，无图像判定）
  check      结构性校验（不含任何图像分析）
  paths      输出目录按日期隔离
"""
__all__ = ["config", "glyphs", "pdf_layout", "llm", "answers", "compose", "check", "paths"]
