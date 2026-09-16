from sentence_transformers import SentenceTransformer
m = SentenceTransformer(r'F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master')
v = m.encode('测试一句话', normalize_embeddings=True)
print('dim:', v.shape)