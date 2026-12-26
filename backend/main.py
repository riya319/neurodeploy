from contextlib import asynccontextmanager
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib

try:
    from defusedxml import ElementTree as ET

    _USING_DEFUSED_XML = True
except ImportError:
    import xml.etree.ElementTree as ET

    _USING_DEFUSED_XML = False

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from chat_database import (
    initialize_database,
    create_conversation,
    get_conversations,
    get_conversation,
    get_messages,
    save_message,
    delete_conversation,
)
from services.repomind import index_repository, ask_repository, normalize_repo_url

MAX_MANIFEST_BYTES = 2 * 1024 * 1024  # 2 MB cap per manifest file


def _validate_github_repo_url(repo_url):
    """Validate that repo_url is an HTTP(S) GitHub owner/repo URL."""
    parsed_url = urlparse(repo_url)
    try:
        port = parsed_url.port
    except ValueError:
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )

    raw_path = parsed_url.path.strip("/")
    path_parts = raw_path.split("/") if raw_path else []
    if (
        parsed_url.scheme not in ("http", "https")
        or (parsed_url.hostname or "").lower() != "github.com"
        or parsed_url.username
        or parsed_url.password
        or port is not None
        or parsed_url.params
        or parsed_url.query
        or parsed_url.fragment
        or len(path_parts) != 2
    ):
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )

    owner, repo = path_parts
    repo_name = repo.removesuffix(".git")
    if (
        not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", owner)
        or not repo_name
        or repo_name in (".", "..")
        or not re.fullmatch(r"[A-Za-z0-9._-]+", repo_name)
    ):
        raise HTTPException(
            status_code=400, detail="Please provide a valid GitHub repository URL."
        )


def _clone_repository(repo_url, target_dir, timeout=120):
    """Perform a shallow non-interactive clone of a public GitHub repository."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", "--", repo_url, target_dir],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=504,
            detail="Cloning the repository timed out. Please try a smaller repository.",
        )
    except FileNotFoundError:
        raise HTTPException(
            status_code=500,
            detail="Git is not installed or unavailable on the server.",
        )

    if result.returncode != 0:
        raise HTTPException(
            status_code=400,
            detail="Could not clone repository. Check if it is public and the URL is correct.",
        )


def _walk_repository_files(repo_path):
    """Collect relative POSIX file paths while skipping .git directory traversal."""
    files = []
    for root, dirnames, filenames in os.walk(repo_path):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        root_path = Path(root)
        for filename in filenames:
            relative_path = (root_path / filename).relative_to(repo_path)
            files.append(relative_path.as_posix())
    return files


def _is_test_file(relative_path):
    """Return True if a path looks like an automated test or spec file."""
    path = Path(relative_path)
    parts_lower = {part.lower() for part in path.parts[:-1]}
    if parts_lower & {"test", "tests", "__tests__", "spec", "specs"}:
        return True
    name_lower = path.name.lower()
    return (
        name_lower.startswith(("test_", "spec_"))
        or "_test." in name_lower
        or ".test." in name_lower
        or ".spec." in name_lower
    )


def _add_dependency(items, name, version, source, category="Other"):
    """Add a normalized dependency record, skipping empty names."""
    name = str(name).strip().strip("\"'")
    version = (
        str(version).strip().strip("\"'") if version is not None else "Not specified"
    )
    if name:
        items.append(
            {
                "name": name,
                "version": version or "Not specified",
                "source": source,
                "category": category,
            }
        )


def _unwrap_poetry_version(value):
    """Normalize a Poetry dependency specification (string, dict, or list of dicts)."""
    if isinstance(value, dict):
        return value.get("version", "See manifest")
    if isinstance(value, list):
        constraints = [
            str(item.get("version", "See manifest"))
            if isinstance(item, dict)
            else str(item)
            for item in value
        ]
        return " | ".join(constraints) or "See manifest"
    return value


def _parse_python_requirement(line, source, items, category="Production"):
    """Parse a common PEP 508 requirement line without installing it."""
    line = line.strip()
    if not line or line.startswith(("#", "-", "http:", "https:")):
        return
    # Strip full-line/inline comments (preceded by whitespace) while keeping URL fragments.
    line = re.sub(r"\s+#.*$", "", line).strip()
    # Remove environment markers, then parse the distribution name (including extras)
    # and its remaining version/direct-reference specifier.
    line = line.split(";", 1)[0].strip()
    match = re.match(
        r"^([A-Za-z0-9][A-Za-z0-9_.-]*(?:\[[A-Za-z0-9_,. -]+\])?)\s*(.*)$",
        line,
    )
    if match:
        _add_dependency(
            items, match.group(1), match.group(2) or "Not pinned", source, category
        )


def _parse_xml_root(text):
    """Parse XML safely, rejecting entity declarations when defusedxml is unavailable."""
    if not _USING_DEFUSED_XML and re.search(r"<!\s*ENTITY\b", text, re.I):
        raise ValueError("Refusing to parse XML containing entity declarations.")
    return ET.fromstring(text)


def extract_repository_dependencies(repo_path, files):
    """Extract dependencies from common ecosystem manifests without installing anything."""
    dependencies = []
    manifests_found = []
    parse_errors = []

    manifest_names = {
        "package.json",
        "requirements.txt",
        "pyproject.toml",
        "Pipfile",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Cargo.toml",
        "go.mod",
        "composer.json",
        "Gemfile",
        "pubspec.yaml",
        "CMakeLists.txt",
        "conanfile.txt",
        "conanfile.py",
        "vcpkg.json",
        "Package.swift",
        "packages.config",
        "requirements-dev.txt",
        "requirements-dev.in",
        "Directory.Packages.props",
    }

    manifest_names_lower = {item.lower() for item in manifest_names}

    for relative in files:
        path = repo_path / relative
        name = path.name
        lower_name = name.lower()
        supported_manifest = (
            lower_name in manifest_names_lower
            or (
                lower_name.startswith("requirements")
                and lower_name.endswith((".txt", ".in"))
            )
            or lower_name.endswith((".csproj", ".fsproj", ".vbproj"))
        )
        if not supported_manifest:
            continue
        manifests_found.append(relative)
        try:
            if path.stat().st_size > MAX_MANIFEST_BYTES:
                parse_errors.append(
                    {
                        "file": relative,
                        "error": f"Manifest exceeds {MAX_MANIFEST_BYTES} byte limit.",
                    }
                )
                continue

            text = path.read_text(encoding="utf-8", errors="ignore")

            if lower_name == "package.json":
                data = json.loads(text)
                for section, category in (
                    ("dependencies", "Production"),
                    ("devDependencies", "Development"),
                    ("optionalDependencies", "Optional"),
                    ("peerDependencies", "Peer"),
                ):
                    values = data.get(section, {})
                    if isinstance(values, dict):
                        for dep_name, version in values.items():
                            _add_dependency(
                                dependencies, dep_name, version, relative, category
                            )

            elif lower_name.startswith("requirements") and lower_name.endswith(
                (".txt", ".in")
            ):
                category = (
                    "Development"
                    if "dev" in lower_name or "test" in lower_name
                    else "Production"
                )
                for line in text.splitlines():
                    _parse_python_requirement(line, relative, dependencies, category)

            elif lower_name in ("pyproject.toml", "pipfile", "cargo.toml"):
                data = tomllib.loads(text)
                if lower_name == "cargo.toml":
                    sections = (
                        ("dependencies", "Production"),
                        ("dev-dependencies", "Development"),
                        ("build-dependencies", "Build"),
                    )
                    for section, category in sections:
                        values = data.get(section, {})
                        if isinstance(values, dict):
                            for dep_name, value in values.items():
                                version = (
                                    value.get("version", "See manifest")
                                    if isinstance(value, dict)
                                    else value
                                )
                                _add_dependency(
                                    dependencies, dep_name, version, relative, category
                                )
                elif lower_name == "pipfile":
                    for section, category in (
                        ("packages", "Production"),
                        ("dev-packages", "Development"),
                    ):
                        values = data.get(section, {})
                        if isinstance(values, dict):
                            for dep_name, version in values.items():
                                _add_dependency(
                                    dependencies, dep_name, version, relative, category
                                )
                else:
                    project = data.get("project", {})
                    for requirement in project.get("dependencies", []):
                        if isinstance(requirement, str):
                            _parse_python_requirement(
                                requirement, relative, dependencies, "Production"
                            )
                    optional = project.get("optional-dependencies", {})
                    if isinstance(optional, dict):
                        for group, requirements in optional.items():
                            for requirement in (
                                requirements if isinstance(requirements, list) else []
                            ):
                                if isinstance(requirement, str):
                                    _parse_python_requirement(
                                        requirement,
                                        relative,
                                        dependencies,
                                        f"Optional ({group})",
                                    )
                    poetry = data.get("tool", {}).get("poetry", {})
                    for section, category in (
                        ("dependencies", "Production"),
                        ("dev-dependencies", "Development"),
                        ("group", "Development"),
                    ):
                        values = poetry.get(section, {})
                        if not isinstance(values, dict):
                            continue
                        if section == "group":
                            for group_data in values.values():
                                if not isinstance(group_data, dict):
                                    continue
                                group_deps = group_data.get("dependencies", {})
                                if not isinstance(group_deps, dict):
                                    continue
                                for dep_name, version in group_deps.items():
                                    _add_dependency(
                                        dependencies,
                                        dep_name,
                                        _unwrap_poetry_version(version),
                                        relative,
                                        category,
                                    )
                        else:
                            for dep_name, version in values.items():
                                if dep_name.lower() != "python":
                                    _add_dependency(
                                        dependencies,
                                        dep_name,
                                        _unwrap_poetry_version(version),
                                        relative,
                                        category,
                                    )
                    # PDM and PEP 735 dependency groups
                    pdm = data.get("tool", {}).get("pdm", {})
                    for group_data in pdm.get("dev-dependencies", {}).values():
                        for requirement in (
                            group_data if isinstance(group_data, list) else []
                        ):
                            if isinstance(requirement, str):
                                _parse_python_requirement(
                                    requirement, relative, dependencies, "Development"
                                )
                    for group_name, requirements in data.get(
                        "dependency-groups", {}
                    ).items():
                        for requirement in (
                            requirements if isinstance(requirements, list) else []
                        ):
                            if isinstance(requirement, str):
                                _parse_python_requirement(
                                    requirement,
                                    relative,
                                    dependencies,
                                    f"Development ({group_name})",
                                )
                    # Hatch environment dependencies
                    for env_data in (
                        data.get("tool", {}).get("hatch", {}).get("envs", {}).values()
                    ):
                        for requirement in (
                            env_data.get("dependencies", [])
                            if isinstance(env_data, dict)
                            else []
                        ):
                            if isinstance(requirement, str):
                                _parse_python_requirement(
                                    requirement, relative, dependencies, "Development"
                                )

            elif lower_name == "pom.xml" or lower_name.endswith(
                (
                    ".csproj",
                    ".fsproj",
                    ".vbproj",
                    "packages.config",
                    "directory.packages.props",
                )
            ):
                root = _parse_xml_root(text)
                if lower_name == "pom.xml":
                    # Only dependency elements inside dependency declarations; do not count
                    # the project's own artifactId or parent artifactId as dependencies.
                    for element in root.iter():
                        if element.tag.split("}")[-1] != "dependency":
                            continue
                        fields = {
                            child.tag.split("}")[-1]: (child.text or "").strip()
                            for child in element
                        }
                        group = fields.get("groupId", "")
                        artifact = fields.get("artifactId", "")
                        if artifact:
                            dep_name = f"{group}:{artifact}" if group else artifact
                            _add_dependency(
                                dependencies,
                                dep_name,
                                fields.get("version") or "Managed by Maven",
                                relative,
                            )
                else:
                    for element in root.iter():
                        tag = element.tag.split("}")[-1]
                        if tag in ("PackageReference", "PackageVersion", "package"):
                            attrs = element.attrib
                            dep_name = (
                                attrs.get("Include")
                                or attrs.get("Update")
                                or attrs.get("id")
                            )
                            version = (
                                attrs.get("Version")
                                or attrs.get("version")
                                or "See manifest"
                            )
                            for child in element:
                                if (
                                    child.tag.split("}")[-1]
                                    in ("Version", "VersionOverride")
                                    and child.text
                                ):
                                    version = child.text.strip()
                            if dep_name:
                                _add_dependency(
                                    dependencies, dep_name, version, relative
                                )

            elif lower_name in ("build.gradle", "build.gradle.kts"):
                pattern = r"(implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|classpath)\s*(?:\(\s*)?['\"]([^'\"]+)['\"]"
                for match in re.finditer(pattern, text):
                    configuration = match.group(1)
                    coordinate = match.group(2)
                    parts = coordinate.split(":")
                    dep_name = ":".join(parts[:2]) if len(parts) >= 2 else coordinate
                    version = parts[2] if len(parts) >= 3 else "Not pinned"
                    category = (
                        "Development"
                        if "test" in configuration.lower()
                        else "Production"
                    )
                    _add_dependency(dependencies, dep_name, version, relative, category)

            elif lower_name == "go.mod":
                in_block = False
                for line in text.splitlines():
                    line = line.strip()
                    if line.startswith("require ("):
                        in_block = True
                        continue
                    if in_block and line == ")":
                        in_block = False
                        continue
                    if line.startswith("require "):
                        parts = line.split()
                        if len(parts) >= 3:
                            _add_dependency(dependencies, parts[1], parts[2], relative)
                    elif in_block and line and not line.startswith("//"):
                        parts = line.split()
                        if len(parts) >= 2:
                            _add_dependency(dependencies, parts[0], parts[1], relative)

            elif lower_name == "composer.json":
                data = json.loads(text)
                for section, category in (
                    ("require", "Production"),
                    ("require-dev", "Development"),
                ):
                    values = data.get(section, {})
                    if isinstance(values, dict):
                        for dep_name, version in values.items():
                            if dep_name != "php":
                                _add_dependency(
                                    dependencies, dep_name, version, relative, category
                                )

            elif lower_name == "gemfile":
                for match in re.finditer(
                    r"^\s*gem\s+['\"]([^'\"]+)['\"](?:\s*,\s*['\"]([^'\"]+)['\"])?",
                    text,
                    re.M,
                ):
                    _add_dependency(
                        dependencies,
                        match.group(1),
                        match.group(2) or "Not pinned",
                        relative,
                    )

            elif lower_name == "pubspec.yaml":
                section = None
                dep_indent = None
                for raw_line in text.splitlines():
                    stripped = raw_line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    indent = len(raw_line) - len(raw_line.lstrip(" "))
                    if indent == 0 and stripped.endswith(":"):
                        section = stripped[:-1].strip()
                        dep_indent = None
                    elif section in ("dependencies", "dev_dependencies") and indent > 0:
                        if dep_indent is None:
                            dep_indent = indent
                        if indent != dep_indent or ":" not in stripped:
                            continue
                        dep_name, version = stripped.split(":", 1)
                        dep_name = dep_name.strip()
                        if dep_name not in ("flutter", "sdk"):
                            version = re.sub(r"\s+#.*$", "", version).strip()
                            _add_dependency(
                                dependencies,
                                dep_name,
                                version or "See manifest",
                                relative,
                                (
                                    "Development"
                                    if section == "dev_dependencies"
                                    else "Production"
                                ),
                            )

            elif lower_name == "cmakelists.txt":
                for match in re.finditer(
                    r"find_package\s*\(\s*([A-Za-z0-9_.+-]+)(?:\s+([A-Za-z0-9_.+-]+))?",
                    text,
                    re.I,
                ):
                    _add_dependency(
                        dependencies,
                        match.group(1),
                        match.group(2) or "Not specified",
                        relative,
                    )

            elif lower_name == "conanfile.txt":
                in_requires = False
                for line in text.splitlines():
                    line = line.strip()
                    if line.startswith("["):
                        in_requires = line.lower() == "[requires]"
                    elif in_requires and line and not line.startswith("#"):
                        _add_dependency(
                            dependencies, line.split("/", 1)[0], line, relative
                        )

            elif lower_name == "conanfile.py":
                conan_ref_pattern = r"[A-Za-z0-9_.+-]+/[A-Za-z0-9_.+*<>!=-]+"
                for match in re.finditer(
                    rf"self\.(?:requires|tool_requires|test_requires|build_requires)\s*\(\s*['\"]({conan_ref_pattern})['\"]",
                    text,
                ):
                    ref = match.group(1)
                    _add_dependency(dependencies, ref.split("/", 1)[0], ref, relative)
                for block in re.finditer(
                    r"^\s*requires\s*=\s*(?:\(([^)]*)\)|\[([^\]]*)\]|['\"]("
                    + conan_ref_pattern
                    + r")['\"])",
                    text,
                    re.M | re.S,
                ):
                    if block.group(3):
                        ref = block.group(3)
                        _add_dependency(
                            dependencies, ref.split("/", 1)[0], ref, relative
                        )
                    else:
                        body = block.group(1) or block.group(2) or ""
                        for ref_match in re.finditer(
                            rf"['\"]({conan_ref_pattern})['\"]", body
                        ):
                            ref = ref_match.group(1)
                            _add_dependency(
                                dependencies, ref.split("/", 1)[0], ref, relative
                            )

            elif lower_name == "vcpkg.json":
                data = json.loads(text)
                for item in data.get("dependencies", []):
                    if isinstance(item, str):
                        _add_dependency(dependencies, item, "See manifest", relative)
                    elif isinstance(item, dict) and item.get("name"):
                        _add_dependency(
                            dependencies,
                            item["name"],
                            item.get("version", item.get("version>=", "See manifest")),
                            relative,
                        )

            elif lower_name == "package.swift":
                for match in re.finditer(
                    r"\.package\s*\([^)]*?(?:url|path)\s*:\s*['\"]([^'\"]+)['\"]",
                    text,
                    re.S,
                ):
                    _add_dependency(
                        dependencies,
                        match.group(1).rstrip("/").split("/")[-1].removesuffix(".git"),
                        "See Package.swift",
                        relative,
                    )

        except Exception as error:
            parse_errors.append({"file": relative, "error": str(error)[:250]})

    # Remove duplicate entries while preserving the first occurrence.
    unique = []
    seen = set()
    for item in dependencies:
        key = (item["name"].lower(), item["source"], item["category"])
        if key not in seen:
            seen.add(key)
            unique.append(item)

    return unique, manifests_found, parse_errors


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    yield


app = FastAPI(title="NeuroDeploy Backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RepositoryRequest(BaseModel):
    repo_url: str


class RepoMindQuestion(BaseModel):
    repo_url: str
    question: str
    conversation_id: int | None = None


class CreateConversationRequest(BaseModel):
    repo_url: str
    repo_name: str
    title: str = "New Chat"


class SaveMessageRequest(BaseModel):
    role: str
    content: str
    sources: list = Field(default_factory=list)


@app.post("/repomind/conversations")
def create_chat(data: CreateConversationRequest):
    repo_url = data.repo_url.strip()
    repo_name = data.repo_name.strip()
    title = data.title.strip() or "New Chat"

    if not repo_url or not repo_name:
        raise HTTPException(
            status_code=400, detail="Repository URL and name are required."
        )

    conversation_id = create_conversation(repo_url, repo_name, title)

    return {
        "id": conversation_id,
        "repo_url": repo_url,
        "repo_name": repo_name,
        "title": title,
    }


@app.get("/repomind/conversations")
def list_chats():
    return get_conversations()


@app.get("/repomind/conversations/{conversation_id}/messages")
def list_chat_messages(conversation_id: int):
    if not get_conversation(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return get_messages(conversation_id)


@app.post("/repomind/conversations/{conversation_id}/messages")
def add_chat_message(conversation_id: int, data: SaveMessageRequest):
    if data.role not in ("user", "assistant"):
        raise HTTPException(status_code=400, detail="Invalid message role.")

    content = data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    saved = save_message(conversation_id, data.role, content, data.sources)

    if not saved:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return {"message": "Message saved successfully."}


@app.delete("/repomind/conversations/{conversation_id}")
def remove_chat(conversation_id: int):
    deleted = delete_conversation(conversation_id)

    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return {"message": "Conversation deleted successfully."}


@app.get("/")
def home():
    return {"message": "NeuroDeploy Backend is running"}


@app.post("/analyze")
def analyze_repository(data: RepositoryRequest):
    repo_url = data.repo_url.strip()
    _validate_github_repo_url(repo_url)

    temp_dir = tempfile.mkdtemp()

    try:
        _clone_repository(repo_url, temp_dir)

        repo_path = Path(temp_dir)
        files = _walk_repository_files(repo_path)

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

        ignored_technology_dirs = {
            "docs",
            "doc",
            "documentation",
            "docs_src",
            "examples",
            "example",
            "tests",
            "test",
            "fixtures",
            "vendor",
            "node_modules",
        }

        def is_application_file(file_path):
            parts = Path(file_path).parts
            return not any(part.lower() in ignored_technology_dirs for part in parts)

        application_files = [file for file in files if is_application_file(file)]
        application_lower_files = [file.lower() for file in application_files]

        if any(Path(file).name.lower() == "package.json" for file in application_files):
            technologies.append("Node.js")

        if any(file.endswith((".jsx", ".tsx")) for file in application_lower_files):
            technologies.append("React")

        if any(file.endswith(".astro") for file in application_lower_files):
            technologies.append("Astro")

        if any(file.endswith((".ts", ".tsx")) for file in application_lower_files):
            technologies.append("TypeScript")

        if any(file.endswith(".py") for file in application_lower_files):
            technologies.append("Python")

        if any(file.endswith(".java") for file in application_lower_files):
            technologies.append("Java")

        if any(file.endswith(".go") for file in application_lower_files):
            technologies.append("Go")

        if any(file.endswith(".rs") for file in application_lower_files):
            technologies.append("Rust")

        if any(file.endswith(".html") for file in application_lower_files):
            technologies.append("HTML")

        if any(file.endswith(".css") for file in application_lower_files):
            technologies.append("CSS")

        if any(
            Path(file).name.lower() in {"requirements.txt", "pyproject.toml", "pipfile"}
            for file in files
        ):
            technologies.append("Python Dependencies")

        if any(Path(file).name.lower() == "dockerfile" for file in files):
            technologies.append("Docker")

        important_files = []

        important_file_names = [
            "package.json",
            "requirements.txt",
            "pyproject.toml",
            "Pipfile",
            "build.gradle",
            "build.gradle.kts",
            "composer.json",
            "Gemfile",
            "pubspec.yaml",
            "CMakeLists.txt",
            "conanfile.txt",
            "conanfile.py",
            "vcpkg.json",
            "Package.swift",
            "Dockerfile",
            "pom.xml",
            "README.md",
            "vite.config.js",
            ".env.example",
            "Cargo.toml",
            "go.mod",
        ]

        important_names_lower = {name.lower() for name in important_file_names}
        for file in files:
            lower_file_name = Path(file).name.lower()
            if lower_file_name in important_names_lower or lower_file_name.endswith(
                (".csproj", ".fsproj", ".vbproj")
            ):
                important_files.append(file)

        file_descriptions = {
            "package.json": "Contains project dependencies and scripts",
            "requirements.txt": "Lists Python project dependencies",
            "pyproject.toml": "Defines Python project metadata and dependencies",
            "pipfile": "Defines Python packages managed by Pipenv",
            "build.gradle": "Defines Gradle build configuration and dependencies",
            "build.gradle.kts": "Defines Gradle Kotlin build configuration and dependencies",
            "composer.json": "Defines PHP project dependencies",
            "gemfile": "Defines Ruby project dependencies",
            "pubspec.yaml": "Defines Dart or Flutter project dependencies",
            "cmakelists.txt": "Defines C/C++ build configuration and package requirements",
            "conanfile.txt": "Defines C/C++ dependencies managed by Conan",
            "conanfile.py": "Defines C/C++ dependencies managed by Conan",
            "vcpkg.json": "Defines C/C++ dependencies managed by vcpkg",
            "package.swift": "Defines Swift package dependencies",
            "dockerfile": "Defines instructions to build a Docker image",
            "pom.xml": "Manages Java project dependencies using Maven",
            "readme.md": "Provides project documentation and instructions",
            "vite.config.js": "Contains Vite development configuration",
            ".env.example": "Shows required environment variables",
            "cargo.toml": "Manages Rust project dependencies",
            "go.mod": "Defines Go module dependencies",
        }

        repository_insights = [
            {
                "file": file,
                "description": file_descriptions.get(
                    Path(file).name.lower(), "Important project configuration file"
                ),
            }
            for file in important_files
        ]

        dependencies, dependency_files, dependency_parse_errors = (
            extract_repository_dependencies(repo_path, files)
        )

        readme_content = ""
        repository_summary = "No README description available."

        # Prefer a root README, then search nested directories. Match case-insensitively.
        readme_candidates = [
            repo_path / relative
            for relative in files
            if Path(relative).name.lower().startswith("readme")
            and Path(relative).suffix.lower() in (".md", ".markdown", ".txt", "")
        ]
        readme_candidates.sort(
            key=lambda candidate: (
                len(candidate.relative_to(repo_path).parts),
                candidate.as_posix().lower(),
            )
        )
        for readme_path in readme_candidates:
            try:
                readme_content = readme_path.read_text(
                    encoding="utf-8", errors="ignore"
                )[:20000]
                for line in readme_content.splitlines():
                    line = line.strip()
                    cleaned = re.sub(r"<[^>]+>", " ", line)
                    cleaned = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cleaned)
                    cleaned = re.sub(r"[`*_>#]", " ", cleaned).strip()
                    if cleaned and not line.startswith(("<!--", "![", "[", "#")):
                        repository_summary = cleaned[:250]
                        break
                if (
                    repository_summary == "No README description available."
                    and readme_content
                ):
                    repository_summary = re.sub(
                        r"<[^>]+>", " ", readme_content.splitlines()[0]
                    ).strip()[:250]
                break
            except Exception as error:
                print(f"Could not read README {readme_path}: {error}")

        # Classify using strong source/configuration signals. Documentation,
        # examples and static HTML files alone must not turn a backend into full stack.
        dependency_names = {
            re.sub(r"\[.*\]$", "", dependency.get("name", ""))
            .lower()
            .replace("_", "-")
            for dependency in dependencies
        }

        # A framework's own repository may not list itself as a dependency.
        # Read its declared package name so repositories such as FastAPI are
        # classified from their project identity as well as their dependencies.
        project_identity_names = set()
        for manifest_path in dependency_files:
            if Path(manifest_path).name.lower() == "pyproject.toml":
                try:
                    manifest_data = tomllib.loads(
                        (repo_path / manifest_path).read_text(
                            encoding="utf-8", errors="ignore"
                        )
                    )
                    project_name = manifest_data.get("project", {}).get("name")
                    if project_name:
                        project_identity_names.add(
                            str(project_name).lower().replace("_", "-")
                        )
                    poetry_name = (
                        manifest_data.get("tool", {}).get("poetry", {}).get("name")
                    )
                    if poetry_name:
                        project_identity_names.add(
                            str(poetry_name).lower().replace("_", "-")
                        )
                except Exception:
                    pass

        dependency_names |= project_identity_names

        ignored_path_parts = {
            "docs",
            "doc",
            "documentation",
            "examples",
            "example",
            "tests",
            "test",
            "fixtures",
            "vendor",
            "node_modules",
        }

        def is_product_source(path):
            parts = Path(path).parts
            return not any(part.lower() in ignored_path_parts for part in parts)

        product_paths = [path for path in files if is_product_source(path)]
        product_lower_paths = [path.lower() for path in product_paths]

        frontend_packages = {
            "react",
            "vue",
            "angular",
            "@angular/core",
            "svelte",
            "astro",
            "next",
            "nuxt",
            "vite",
            "react-dom",
        }
        backend_packages = {
            "express",
            "fastify",
            "koa",
            "@nestjs/core",
            "fastapi",
            "flask",
            "django",
            "spring-boot-starter-web",
            "gin-gonic/gin",
            "actix-web",
            "laravel/framework",
        }

        frontend_package_signal = bool(dependency_names & frontend_packages)
        backend_package_signal = bool(dependency_names & backend_packages)

        frontend_framework_source_signal = any(
            path.endswith((".jsx", ".tsx", ".vue", ".svelte"))
            for path in product_lower_paths
        )
        # Plain HTML/CSS counts as frontend only when it is part of the
        # product source tree, not merely documentation assets.
        plain_html_frontend_signal = any(
            path.endswith(".html") for path in product_lower_paths
        ) and any(
            part in ("src", "app", "pages", "client", "frontend", "web")
            for path in product_lower_paths
            for part in path.split("/")
        )

        backend_source_signal = any(
            Path(path).name.lower()
            in {
                "manage.py",
                "asgi.py",
                "wsgi.py",
                "server.js",
                "server.ts",
                "program.cs",
            }
            for path in product_paths
        ) or any(
            path.endswith((".py", ".js", ".ts", ".java", ".go", ".rs", ".php"))
            and any(
                token in path.lower()
                for token in (
                    "/routes/",
                    "/controllers/",
                    "/api/",
                    "/handlers/",
                    "/server/",
                )
            )
            for path in product_paths
        )

        # A backend framework is stronger evidence than generic HTML files that
        # may belong to docs, demos or templates, but component files still count.
        has_frontend = (
            frontend_package_signal
            or frontend_framework_source_signal
            or (plain_html_frontend_signal and not backend_package_signal)
        )
        has_backend = backend_package_signal or backend_source_signal

        if has_frontend and has_backend:
            project_type = "Full Stack"
        elif has_frontend:
            project_type = "Frontend"
        elif has_backend:
            project_type = "Backend"
        elif any(
            Path(path).name.lower()
            in {
                "cargo.toml",
                "go.mod",
                "pom.xml",
                "build.gradle",
                "build.gradle.kts",
                "cmakelists.txt",
                "package.swift",
                "pyproject.toml",
            }
            for path in files
        ):
            project_type = "Library / Application"
        else:
            project_type = "Unknown / Not enough evidence"

        health_score = 0

        if readme_content:
            health_score += 20

        if dependencies:
            health_score += 20

        if important_files:
            health_score += 20

        if any(_is_test_file(file) for file in files):
            health_score += 20

        has_license = any(
            Path(file).name.lower() in {"license", "license.md", "license.txt"}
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
            "dependency_files": dependency_files,
            "dependency_parse_errors": dependency_parse_errors,
            "dependency_detection": {
                "status": (
                    "parsed"
                    if dependencies
                    else (
                        "manifests_found_no_dependencies"
                        if dependency_files
                        else "no_supported_manifest_found"
                    )
                ),
                "manifests_found": len(dependency_files),
                "dependencies_found": len(dependencies),
            },
            "repository_summary": repository_summary,
            "readme": readme_content,
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500, detail=f"Repository analysis failed: {str(error)}"
        )

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/repomind/index")
def index_repo(data: RepositoryRequest):
    repo_url = data.repo_url.strip()
    _validate_github_repo_url(repo_url)

    temp_dir = tempfile.mkdtemp()

    try:
        _clone_repository(repo_url, temp_dir)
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
    _validate_github_repo_url(repo_url)

    if not question:
        raise HTTPException(status_code=400, detail="Please enter a question.")

    try:
        chat_history = []

        if data.conversation_id is not None:
            conversation = get_conversation(data.conversation_id)

            if not conversation:
                raise HTTPException(status_code=404, detail="Conversation not found.")

            if normalize_repo_url(conversation["repo_url"]) != normalize_repo_url(
                repo_url
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Conversation does not belong to this repository.",
                )

            chat_history = get_messages(data.conversation_id)

            # The current user question is already saved by the frontend.
            # Remove it so it is not sent twice to the AI.
            if (
                chat_history
                and chat_history[-1]["role"] == "user"
                and chat_history[-1]["content"].strip() == question
            ):
                chat_history = chat_history[:-1]

        return ask_repository(repo_url, question, chat_history=chat_history)

    except HTTPException:
        raise

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except Exception as error:
        raise HTTPException(
            status_code=500, detail=f"AI question answering failed: {str(error)}"
        )
