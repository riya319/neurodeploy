from pathlib import Path

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
}

SUPPORTED_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".cpp",
    ".c",
    ".html",
    ".css",
    ".go",
    ".rs",
    ".php",
    ".rb",
}


def chunk_repository(repo_path, chunk_size=50, overlap=10):
    chunks = []

    repo_path = Path(repo_path)

    for file_path in repo_path.rglob("*"):

        if not file_path.is_file():
            continue

        if any(part in IGNORED_DIRS for part in file_path.parts):
            continue

        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        try:
            if file_path.stat().st_size > 100_000:
                continue

            content = file_path.read_text(encoding="utf-8", errors="ignore")

            lines = content.splitlines()

            start = 0

            while start < len(lines):

                end = min(start + chunk_size, len(lines))

                chunk_text = "\n".join(lines[start:end])

                if chunk_text.strip():
                    chunks.append(
                        {
                            "file": file_path.relative_to(repo_path).as_posix(),
                            "start_line": start + 1,
                            "end_line": end,
                            "content": chunk_text,
                        }
                    )

                if end == len(lines):
                    break

                start = end - overlap

        except Exception as error:
            print(f"Could not process {file_path}: {error}")

    return chunks
