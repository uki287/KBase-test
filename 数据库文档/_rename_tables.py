# -*- coding: utf-8 -*-
"""
数据库设计文档 表名重命名脚本
用途：将 user -> sys_user、session -> chat_session（规避 Postgres 保留字与 ORM 语义冲突）。
安全措施：
  1) 使用词边界 + 负向预查，保证 user_id / username / session_id 等列名不被误改；
  2) 跳过 SQL 字面量值 'user'（message.role 的 CHECK 约束）与 prose 中的 user/assistant；
  3) 同步更新索引名与 ER 图中的实体名。
"""
import re

PATH = r"E:\workbuddy-space\KBase\数据库文档\数据库设计文档.md"

s = open(PATH, encoding="utf-8").read()
orig = s


def replace_ident(text: str, old: str, new: str) -> str:
    """替换独立标识符，跳过被引号包裹的字面量与 user/assistant 写法。"""
    out = []
    i = 0
    pattern = re.compile(r"\b" + old + r"\b(?![_a-zA-Z])")
    while True:
        m = pattern.search(text, i)
        if not m:
            out.append(text[i:])
            break
        before = text[m.start() - 1] if m.start() > 0 else ""
        after = text[m.end()] if m.end() < len(text) else ""
        # 跳过字面量值 'user' 与 prose 中的 user/assistant
        if before == "'" or after == "'" or after == "/":
            out.append(text[i:m.end()])
            i = m.end()
            continue
        out.append(text[i:m.start()])
        out.append(new)
        i = m.end()
    return "".join(out)


s = replace_ident(s, "user", "sys_user")
s = replace_ident(s, "session", "chat_session")

# 索引名同步
s = s.replace("idx_user_", "idx_sys_user_")
s = s.replace("idx_session_", "idx_chat_session_")

# ER 图实体名同步（mermaid 中为大写）
s = re.sub(r"\bUSER\b", "SYS_USER", s)
s = re.sub(r"\bSESSION\b", "CHAT_SESSION", s)

open(PATH, "w", encoding="utf-8").write(s)

print("替换完成。")
print("user  ->  sys_user 剩余独立出现:", len(re.findall(r"\bsys_user\b", s)))
print("session -> chat_session 剩余独立出现:", len(re.findall(r"\bchat_session\b", s)))
print("确认未被误伤的列名仍存在:")
print("  user_id:", s.count("user_id"), "| username:", s.count("username"),
      "| session_id:", s.count("session_id"))
print("  字面量 'user' 保留:", s.count("'user'"))
print("文件长度变化:", len(orig), "->", len(s))
