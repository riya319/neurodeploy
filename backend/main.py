from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from urllib.parse import urlparse

import subprocess
import tempfile
import shutil
import json
import re

from pathlib import Path
from collections import Counter

from services.repomind import index_repository, ask_repository

app = FastAPI(title="NeuroDeploy Backend")


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RepositoryRequest(BaseModel):
    repo_url: str


class RepoMindQuestion(BaseModel):
    repo_url: str
    question: str


@app.get("/")
def home():
    return {"message": "NeuroDeploy Backend is running"}


@app.post("/analyze")
def analyze_repository(data: RepositoryRequest):

    repo_url = data.repo_url.strip()
    parsed_url = urlparse(repo_url)

    if parsed_url.hostname != "github.com":
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )

    temp_dir = tempfile.mkdtemp()

    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", repo_url, temp_dir],
            capture_output=True,
            text=True,
            timeout=120,
        )

        if result.returncode != 0:
            raise HTTPException(
                status_code=400,
                detail="Could not clone repository. Check if it is public and the URL is correct.",
            )

        repo_path = Path(temp_dir)

        files = []

        for file in repo_path.rglob("*"):
            if file.is_file():
                relative_path = file.relative_to(repo_path)

                if ".git" not in relative_path.parts:
                    files.append(relative_path.as_posix())

        extensions = Counter(
            Path(file).suffix.lower() for file in files if Path(file).suffix
        )

        language_names = {
            ".js": "JavaScript",
            ".jsx": "JavaScript (React)",
            ".ts": "TypeScript",
            ".tsx": "TypeScript (React)",
            ".py": "Python",
            ".java": "Java",
            ".cpp": "C++",
            ".c": "C",
            ".html": "HTML",
            ".css": "CSS",
            ".go": "Go",
            ".rs": "Rust",
            ".php": "PHP",
            ".rb": "Ruby",
            ".swift": "Swift",
            ".kt": "Kotlin",
        }

        source_extensions = {
            ".js",
            ".jsx",
            ".ts",
            ".tsx",
            ".py",
            ".java",
            ".cpp",
            ".c",
            ".go",
            ".rs",
            ".php",
            ".rb",
            ".swift",
            ".kt",
        }

        source_counts = Counter(
            {
                ext: count
                for ext, count in extensions.items()
                if ext in source_extensions
            }
        )

        if source_counts:
            main_extension = source_counts.most_common(1)[0][0]
        elif extensions:
            main_extension = extensions.most_common(1)[0][0]
        else:
            main_extension = "Unknown"

        main_language = language_names.get(main_extension, main_extension)

        technologies = []

        if any(Path(file).name == "package.json" for file in files):
            technologies.append("Node.js")

        if any(file.endswith((".jsx", ".tsx")) for file in files):
            technologies.append("React")

        if any(file.endswith(".astro") for file in files):
            technologies.append("Astro")

        if any(file.endswith((".ts", ".tsx")) for file in files):
            technologies.append("TypeScript")

        if any(file.endswith(".py") for file in files):
            technologies.append("Python")

        if any(file.endswith(".java") for file in files):
            technologies.append("Java")

        if any(file.endswith(".go") for file in files):
            technologies.append("Go")

        if any(file.endswith(".rs") for file in files):
            technologies.append("Rust")

        if any(file.endswith(".html") for file in files):
            technologies.append("HTML")

        if any(file.endswith(".css") for file in files):
            technologies.append("CSS")

        if any(Path(file).name == "requirements.txt" for file in files):
            technologies.append("Python Dependencies")

        if any(Path(file).name == "Dockerfile" for file in files):
            technologies.append("Docker")

        important_files = []

        important_file_names = [
            "package.json",
            "requirements.txt",
            "Dockerfile",
            "pom.xml",
            "README.md",
            "vite.config.js",
            ".env.example",
            "Cargo.toml",
            "go.mod",
        ]

        for file in files:
            if Path(file).name in important_file_names:
                important_files.append(file)

        file_descriptions = {
            "package.json": "Contains project dependencies and scripts",
            "requirements.txt": "Lists Python project dependencies",
            "Dockerfile": "Defines instructions to build a Docker image",
            "pom.xml": "Manages Java project dependencies using Maven",
            "README.md": "Provides project documentation and instructions",
            "vite.config.js": "Contains Vite development configuration",
            ".env.example": "Shows required environment variables",
            "Cargo.toml": "Manages Rust project dependencies",
            "go.mod": "Defines Go module dependencies",
        }

        repository_insights = []

        for file in important_files:
            file_name = Path(file).name

            repository_insights.append(
                {
                    "file": file,
                    "description": file_descriptions.get(
                        file_name, "Important project configuration file"
                    ),
                }
            )

        dependencies = []

        for file in files:
            file_path = repo_path / file
            file_name = Path(file).name

            try:
                if file_name == "package.json":
                    package_data = json.loads(
                        file_path.read_text(encoding="utf-8", errors="ignore")
                    )

                    for section in ["dependencies", "devDependencies"]:
                        for name, version in package_data.get(section, {}).items():
                            dependencies.append(
                                {
                                    "name": name,
                                    "version": version,
                                    "source": file,
                                    "category": (
                                        "Development"
                                        if section == "devDependencies"
                                        else "Production"
                                    ),
                                }
                            )

                elif file_name == "requirements.txt":
                    content = file_path.read_text(encoding="utf-8", errors="ignore")

                    for line in content.splitlines():
                        line = line.strip()

                        if line and not line.startswith("#"):
                            dependencies.append(
                                {
                                    "name": re.split(r"[<>=!~]", line)[0].strip(),
                                    "version": line,
                                    "source": file,
                                    "category": "Other",
                                }
                            )

                elif file_name == "pom.xml":
                    content = file_path.read_text(encoding="utf-8", errors="ignore")

                    matches = re.findall(
                        r"<artifactId>\s*(.*?)\s*</artifactId>", content
                    )

                    for name in matches:
                        dependencies.append(
                            {
                                "name": name,
                                "version": "See pom.xml",
                                "source": file,
                                "category": "Other",
                            }
                        )

                elif file_name == "Cargo.toml":
                    content = file_path.read_text(encoding="utf-8", errors="ignore")

                    in_dependencies = False

                    for line in content.splitlines():
                        line = line.strip()

                        if line.startswith("["):
                            in_dependencies = line in [
                                "[dependencies]",
                                "[dev-dependencies]",
                                "[build-dependencies]",
                            ]
                            continue

                        if in_dependencies and "=" in line and not line.startswith("#"):
                            name, version = line.split("=", 1)

                            dependencies.append(
                                {
                                    "name": name.strip(),
                                    "version": version.strip(),
                                    "source": file,
                                    "category": "Other",
                                }
                            )

                elif file_name == "go.mod":
                    content = file_path.read_text(encoding="utf-8", errors="ignore")

                    in_require_block = False

                    for line in content.splitlines():
                        line = line.strip()

                        if line.startswith("require ("):
                            in_require_block = True
                            continue

                        if line == ")":
                            in_require_block = False
                            continue

                        if line.startswith("require "):
                            parts = line.split()

                            if len(parts) >= 3:
                                dependencies.append(
                                    {
                                        "name": parts[1],
                                        "version": parts[2],
                                        "source": file,
                                        "category": "Other",
                                    }
                                )

                        elif in_require_block:
                            parts = line.split()

                            if len(parts) >= 2:
                                dependencies.append(
                                    {
                                        "name": parts[0],
                                        "version": parts[1],
                                        "source": file,
                                        "category": "Other",
                                    }
                                )

            except Exception as error:
                print(f"Could not read {file}: {error}")

        readme_content = ""
        repository_summary = "No README description available."

        readme_files = [
            "README.md",
            "README.txt",
            "README",
            "readme.md",
        ]

        for readme_name in readme_files:
            readme_path = repo_path / readme_name

            if readme_path.exists():
                try:
                    readme_content = readme_path.read_text(
                        encoding="utf-8", errors="ignore"
                    )[:3000]

                    for line in readme_content.splitlines():
                        line = line.strip()

                        if line and not line.startswith("<"):
                            repository_summary = line[:250]
                            break

                    break

                except Exception:
                    pass

        project_type = "Unknown"

        dependency_names = {
            dependency.get("name", "").lower() for dependency in dependencies
        }

        has_frontend = (
            "React" in technologies
            or "Astro" in technologies
            or any(
                name in dependency_names
                for name in ["react", "vue", "angular", "astro", "vite"]
            )
        )

        repo_name = repo_url.rstrip("/").split("/")[-1].lower()

        has_backend = (
            "Python" in technologies
            or "Java" in technologies
            or "Go" in technologies
            or repo_name in ["express", "fastify", "nestjs"]
            or any(
                name in dependency_names
                for name in [
                    "express",
                    "fastify",
                    "koa",
                    "@nestjs/core",
                    "flask",
                    "django",
                    "fastapi",
                ]
            )
        )

        if has_frontend and has_backend:
            project_type = "Full Stack"
        elif has_frontend:
            project_type = "Frontend"
        elif has_backend:
            project_type = "Backend"

        health_score = 0

        if readme_content:
            health_score += 20

        if dependencies:
            health_score += 20

        if important_files:
            health_score += 20

        has_tests = any(
            "test" in file.lower() or "spec" in file.lower() for file in files
        )

        if has_tests:
            health_score += 20

        has_license = any(
            Path(file).name.lower() in ["license", "license.md", "license.txt"]
            for file in files
        )

        if has_license:
            health_score += 20

        return {
            "message": "Repository analyzed successfully",
            "repo_url": repo_url,
            "total_files": len(files),
            "file_structure": files[:100],
            "languages": dict(extensions.most_common(10)),
            "main_language": main_language,
            "technologies": technologies,
            "project_type": project_type,
            "health_score": health_score,
            "important_files": important_files,
            "repository_insights": repository_insights,
            "dependencies": dependencies,
            "repository_summary": repository_summary,
            "readme": readme_content,
        }

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/repomind/index")
def index_repo(data: RepositoryRequest):

    repo_url = data.repo_url.strip()
    parsed_url = urlparse(repo_url)

    if (
        parsed_url.scheme not in ["http", "https"]
        or parsed_url.hostname != "github.com"
    ):
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )

    temp_dir = tempfile.mkdtemp()

    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", repo_url, temp_dir],
            capture_output=True,
            text=True,
            timeout=120,
        )

        if result.returncode != 0:
            raise HTTPException(
                status_code=400,
                detail="Could not clone repository. Check the URL and ensure the repository is public.",
            )

        return index_repository(temp_dir, repo_url)

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500, detail=f"Repository indexing failed: {str(error)}"
        )

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/repomind/ask")
def ask_repo(data: RepoMindQuestion):

    repo_url = data.repo_url.strip()
    question = data.question.strip()
    parsed_url = urlparse(repo_url)

    if (
        parsed_url.scheme not in ["http", "https"]
        or parsed_url.hostname != "github.com"
    ):
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )

    if not question:
        raise HTTPException(status_code=400, detail="Please enter a question.")

    try:
        return ask_repository(repo_url, question)

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except Exception as error:
        raise HTTPException(
            status_code=500, detail=f"AI question answering failed: {str(error)}"
        )
