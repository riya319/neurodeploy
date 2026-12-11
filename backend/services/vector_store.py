import chromadb
from pathlib import Path


class VectorStore:

    def __init__(self):
        # Store ChromaDB data locally
        db_path = Path(__file__).resolve().parent.parent / "chroma_db"

        self.client = chromadb.PersistentClient(path=str(db_path))

        self.collection = self.client.get_or_create_collection(
            name="repomind_code", metadata={"hnsw:space": "cosine"}
        )

    def add_chunks(self, repo_id, chunks, embeddings):

        if not chunks:
            return 0

        ids = []
        documents = []
        metadatas = []

        for index, chunk in enumerate(chunks):
            ids.append(f"{repo_id}_{index}")
            documents.append(chunk["content"])

            metadatas.append(
                {
                    "repo_id": repo_id,
                    "file": chunk["file"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                }
            )

        self.collection.upsert(
            ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas
        )

        return len(ids)

    def search(self, repo_id, query_embedding, top_k=5):

        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k,
            where={"repo_id": repo_id},
        )

        return results
