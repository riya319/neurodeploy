import os
import hashlib
from pathlib import Path

from groq import Groq
from dotenv import load_dotenv

from services.code_chunker import chunk_repository
from services.embedding_service import EmbeddingService
from services.vector_store import VectorStore

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)

# Initialize services
embedding_service = None
vector_store = None
groq_client = None


def initialize_services():
    global embedding_service, vector_store, groq_client

    if embedding_service is None:
        embedding_service = EmbeddingService()

    if vector_store is None:
        vector_store = VectorStore()

    if groq_client is None:
        api_key = os.getenv("GROQ_API_KEY")

        if not api_key:
            raise ValueError("GROQ_API_KEY is missing from backend/.env")

        groq_client = Groq(api_key=api_key)


def normalize_repo_url(repo_url):
    """Normalize a repository URL for consistent IDs and comparisons."""
    return repo_url.strip().rstrip("/").removesuffix(".git").rstrip("/").lower()


def create_repo_id(repo_url):
    """Create a unique ID for each repository."""
    return hashlib.sha256(normalize_repo_url(repo_url).encode()).hexdigest()


def index_repository(repo_path, repo_url):
    """Read, chunk, embed and store repository code."""

    initialize_services()

    repo_id = create_repo_id(repo_url)

    chunks = chunk_repository(repo_path)

    if not chunks:
        raise ValueError("No supported source code files found.")

    # Remove old chunks for this repository before re-indexing
    vector_store.collection.delete(where={"repo_id": repo_id})

    texts = [chunk["content"] for chunk in chunks]

    embeddings = embedding_service.generate_embeddings(texts)

    stored_count = vector_store.add_chunks(repo_id, chunks, embeddings)

    return {
        "repo_id": repo_id,
        "total_chunks": stored_count,
        "message": "Repository indexed successfully",
    }


def ask_repository(repo_url, question, chat_history=None):
    """Retrieve relevant code and generate an AI answer."""

    initialize_services()

    repo_id = create_repo_id(repo_url)

    query_embedding = embedding_service.generate_query_embedding(question)

    results = vector_store.search(repo_id, query_embedding, top_k=5)

    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]

    if not documents:
        raise ValueError("Repository is not indexed. Please index it first.")

    context_parts = []

    for document, metadata in zip(documents, metadatas):
        context_parts.append(f"""
File: {metadata['file']}
Lines: {metadata['start_line']}-{metadata['end_line']}

Code:
{document}
""")

    context = "\n".join(context_parts)

    prompt = f"""
You are RepoMind AI, a repository analysis assistant.

Answer the user's question using the repository code context below.

Rules:
1. Give clear and simple explanations.
2. Use the provided code as your main source.
3. Mention file names whenever relevant.
4. Do not invent code or functionality.
5. If the context does not contain the answer, clearly say so.

Repository context:
{context}

User question:
{question}
"""

    messages = [
        {"role": "system", "content": "You are a helpful code analysis assistant."}
    ]

    if chat_history:
        for entry in chat_history[-10:]:
            role = entry.get("role")
            content = str(entry.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

    messages.append({"role": "user", "content": prompt})

    response = groq_client.chat.completions.create(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        messages=messages,
        temperature=0.2,
    )

    return {
        "answer": response.choices[0].message.content,
        "sources": [
            {
                "file": metadata["file"],
                "start_line": metadata["start_line"],
                "end_line": metadata["end_line"],
            }
            for metadata in metadatas
        ],
    }
