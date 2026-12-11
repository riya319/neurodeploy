from sentence_transformers import SentenceTransformer


class EmbeddingService:

    def __init__(self):
        # Load the Hugging Face embedding model
        self.model = SentenceTransformer("all-MiniLM-L6-v2")

    def generate_embeddings(self, texts):
        """
        Convert code chunks into numerical vectors.
        """

        if not texts:
            return []

        embeddings = self.model.encode(
            texts, convert_to_numpy=True, show_progress_bar=False
        )

        return embeddings.tolist()

    def generate_query_embedding(self, query):
        """
        Convert the user's question into a vector.
        """

        embedding = self.model.encode([query], convert_to_numpy=True)

        return embedding[0].tolist()
