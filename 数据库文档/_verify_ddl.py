# -*- coding: utf-8 -*-
"""
数据库设计文档 DDL 冒烟测试
用途：从《数据库设计文档.md》中提取全部 SQL 代码块，在内存 SQLite 中实际执行，
      验证建表语法、外键级联、审计字段、父子 chunk 回带、UPSERT 聚合是否可用。
"""
import re
import sqlite3

DOC = r"E:\workbuddy-space\KBase\数据库文档\数据库设计文档.md"

# 1) 提取文档中所有 ```sql 代码块里的建表/建索引语句
md = open(DOC, encoding="utf-8").read()
blocks = re.findall(r"```sql\n(.*?)```", md, re.S)
stmts = [
    s.strip()
    for b in blocks
    for s in b.split(";")
    if s.strip().upper().startswith(("CREATE", "INSERT OR IGNORE"))
]
print("提取到 DDL 语句数:", len(stmts))

con = sqlite3.connect(":memory:")
con.execute("PRAGMA foreign_keys=ON")

ok = fail = 0
for s in stmts:
    try:
        con.execute(s)
        ok += 1
    except Exception as e:
        fail += 1
        print("FAIL:", s.split("\n")[0][:70], "->", e)
print(f"DDL 执行结果: 成功 {ok} / 失败 {fail}")

# 2) 种子数据：企业 + 管理员 + 普通用户（表名已改为 sys_user，规避 Postgres 保留字）
con.execute("INSERT INTO enterprise(id,name,status) VALUES (1,'默认企业',1)")
con.execute("INSERT INTO sys_user(id,enterprise_id,username,password_hash,role) VALUES (1,1,'admin','h','admin')")
con.execute("INSERT INTO sys_user(id,enterprise_id,username,password_hash,role) VALUES (2,1,'bob','h','customer')")

# 3) 文档 + 父块/子块（验证 parent_id 自关联）
con.execute(
    "INSERT INTO document(id,enterprise_id,file_name,file_type,file_size,file_hash,"
    "storage_path,status,created_by) VALUES (1,1,'售后政策.pdf','pdf',2048,'abc','/p/a.pdf','completed',1)"
)
con.execute(
    "INSERT INTO chunk(id,doc_id,enterprise_id,parent_id,chunk_index,content,doc_name,"
    "section_path,char_start,char_end,created_by) VALUES (1,1,1,NULL,0,'第三章全文','售后政策.pdf','第三章',0,500,1)"
)
con.execute(
    "INSERT INTO chunk(id,doc_id,enterprise_id,parent_id,chunk_index,content,doc_name,"
    "section_path,char_start,char_end,created_by) VALUES (2,1,1,1,1,'七天无理由退换货','售后政策.pdf','第三章>3.2',0,120,1)"
)
con.execute(
    "INSERT INTO chunk(id,doc_id,enterprise_id,parent_id,chunk_index,content,doc_name,"
    "section_path,char_start,char_end,created_by) VALUES (3,1,1,1,2,'运费承担说明','售后政策.pdf','第三章>3.3',120,260,1)"
)
con.execute("INSERT INTO vector_index(vector_id,chunk_id,doc_id,enterprise_id) VALUES (0,2,1,1),(1,3,1,1)")
con.commit()

# 4) 验证文档列表带审计信息（上传人）
print("\n[11.1] 文档列表(上传人/使用次数):",
      con.execute(
          "SELECT d.file_name, d.use_count, uc.username AS created_by_name "
          "FROM document d LEFT JOIN sys_user uc ON uc.id=d.created_by WHERE d.enterprise_id=:e",
          {"e": 1},
      ).fetchall())

# 5) 验证父子 chunk 回带
print("[11.4] 父子回带:",
      con.execute(
          "SELECT DISTINCT c.id, c.content FROM chunk c WHERE c.id IN ("
          "  SELECT parent_id FROM chunk WHERE id IN (2,3) AND parent_id IS NOT NULL"
          "  UNION SELECT id FROM chunk WHERE id IN (2,3)) ORDER BY c.chunk_index"
      ).fetchall())

# 6) 验证使用统计更新（审计字段：最后使用人/时间/次数）
con.execute(
    "UPDATE document SET use_count=use_count+1, last_used_at=datetime('now','localtime'), "
    "last_used_by=:u WHERE id IN (1) AND enterprise_id=:e", {"u": 2, "e": 1}
)
con.execute(
    "UPDATE chunk SET use_count=use_count+1, last_used_at=datetime('now','localtime'), "
    "last_used_by=:u WHERE id IN (2,3)", {"u": 2}
)
con.commit()
print("[11.5] 更新后文档(次数/使用人/时间非空):",
      con.execute("SELECT use_count, last_used_by, last_used_at IS NOT NULL FROM document WHERE id=1").fetchone())
print("[11.5] 更新后 chunk:", con.execute("SELECT id, use_count FROM chunk WHERE id IN (2,3)").fetchall())

# 7) 验证统计 UPSERT 聚合
for _ in range(3):
    con.execute(
        "INSERT INTO stat_daily(stat_date,enterprise_id,qa_count,hit_count,refuse_count) "
        "VALUES(:d,:e,1,:h,:r) ON CONFLICT(stat_date,enterprise_id) DO UPDATE SET "
        "qa_count=qa_count+1, hit_count=hit_count+excluded.hit_count, "
        "refuse_count=refuse_count+excluded.refuse_count, updated_at=datetime('now','localtime')",
        {"d": "2026-09-08", "e": 1, "h": 1, "r": 0},
    )
con.commit()
print("[11.6] UPSERT 聚合:", con.execute("SELECT stat_date, qa_count, hit_count FROM stat_daily").fetchall())
print("[11.7] 命中率:",
      con.execute(
          "SELECT CASE WHEN SUM(qa_count)=0 THEN 0 ELSE 1.0*SUM(hit_count)/SUM(qa_count) END "
          "FROM stat_daily WHERE enterprise_id=1"
      ).fetchone())

# 8) 验证审计日志写入
con.execute(
    "INSERT INTO audit_log(enterprise_id,user_id,action,target_type,target_id,detail) "
    "VALUES (1,2,'query','document','1','{\"hits\":2}')"
)
con.commit()
print("[审计] 日志:", con.execute("SELECT user_id, action, target_type, detail FROM audit_log").fetchone())

# 9) 验证级联删除（文档删除 -> chunk / vector_index 自动清理）
con.execute("DELETE FROM document WHERE id=1")
con.commit()
print("[级联] 删除文档后 chunk 数:", con.execute("SELECT COUNT(*) FROM chunk").fetchone()[0],
      "| vector_index 数:", con.execute("SELECT COUNT(*) FROM vector_index").fetchone()[0])

print("\n全部冒烟测试完成。")
