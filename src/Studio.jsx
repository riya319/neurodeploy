import React, { useMemo, useState } from "react";
import "./Studio.css";
import ReactMarkdown from "react-markdown";

const API_BASE = "http://127.0.0.1:8000";

const NAVIGATION = [
  { id: "overview", label: "Overview", icon: "⌂", group: "WORKSPACE" },
  { id: "analysis", label: "Repository Analysis", icon: "⌘", group: "WORKSPACE" },
  { id: "explorer", label: "Code Explorer", icon: "▤", group: "WORKSPACE" },
  { id: "repomind", label: "RepoMind AI", icon: "✦", group: "INTELLIGENCE" },
  { id: "dependencies", label: "Dependency Graph", icon: "⌁", group: "INTELLIGENCE" },
  { id: "preview", label: "Live Preview", icon: "◇", group: "DEPLOYMENT" },
  { id: "telemetry", label: "Telemetry & Logs", icon: "▥", group: "DEPLOYMENT" },
  { id: "doctor", label: "AI Doctor", icon: "✚", group: "TOOLS" },
  { id: "readme", label: "README Generator", icon: "▧", group: "TOOLS" },
];

const PAGE_DETAILS = {
  overview: ["Repository overview", "A quick view of the currently analysed repository."],
  analysis: ["Repository Analysis", "Languages, technologies, important files and repository health."],
  explorer: ["Code Explorer", "Browse the folders and files detected in this repository."],
  repomind: ["RepoMind AI", "Repository-aware questions and answers. AI answers require the RepoMind API to be connected."],
  dependencies: ["Dependency Graph", "Review dependencies detected from this repository's dependency files."],
  preview: ["Live Preview", "Preview status for the selected repository. Launching requires the deployment API."],
  telemetry: ["Telemetry & Logs", "Runtime information for the selected repository, when a process has been launched."],
  doctor: ["AI Doctor", "Basic repository checks based on the analysis results. Runtime diagnosis requires logs."],
  readme: ["README Generator", "View the README found in this repository and its available project information."],
};

function buildFileTree(files = []) {
  const root = {};

  files.forEach((file) => {
    const parts = String(file).split("/").filter(Boolean);
    let current = root;

    parts.forEach((part, index) => {
      if (!current[part]) {
        current[part] = {
          name: part,
          children: {},
          isFile: index === parts.length - 1,
        };
      }

      current = current[part].children;
    });
  });

  return root;
}

function StatCard({ label, value, detail }) {
  return (
    <div className="summary-card">
      <span>{label}</span>
      <h2>{value ?? "—"}</h2>
      {detail && <small>{detail}</small>}
    </div>
  );
}

function Studio() {
  const [repoUrl, setRepoUrl] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [analysis, setAnalysis] = useState(null);
  const [activePage, setActivePage] = useState("overview");
  const [expandedFolders, setExpandedFolders] = useState({});
  const [fileSearch, setFileSearch] = useState("");

  const activeItem =
    NAVIGATION.find((item) => item.id === activePage) || NAVIGATION[0];

  const fileStructure = analysis?.file_structure || [];

  const fileTree = useMemo(
    () => buildFileTree(fileStructure),
    [fileStructure]
  );

  const dependencies = analysis?.dependencies || [];

  const productionDeps = dependencies.filter(
    (dep) => dep.category === "Production"
  );

  const developmentDeps = dependencies.filter(
    (dep) => dep.category === "Development"
  );

  const filteredFiles = fileStructure.filter((file) =>
    file.toLowerCase().includes(fileSearch.toLowerCase())
  );

  const toggleFolder = (path) => {
    setExpandedFolders((old) => ({
      ...old,
      [path]: !old[path],
    }));
  };

  const renderFileTree = (tree, parentPath = "") =>
    Object.values(tree).map((node) => {
      const path = parentPath
        ? `${parentPath}/${node.name}`
        : node.name;

      const expanded = Boolean(expandedFolders[path]);

      if (node.isFile) {
        return (
          <div className="tree-file" key={path}>
            📄 {node.name}
          </div>
        );
      }

      return (
        <div className="tree-folder-container" key={path}>
          <button
            type="button"
            className="tree-folder"
            onClick={() => toggleFolder(path)}
          >
            {expanded ? "📂" : "📁"} {node.name}
          </button>

          {expanded && (
            <div className="tree-children">
              {renderFileTree(node.children, path)}
            </div>
          )}
        </div>
      );
    });

  const handleAnalyze = async (event) => {
    event?.preventDefault();

    setError("");

    const url = repoUrl.trim().replace(/\/$/, "");

    if (!/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/.test(url)) {
      setError("Please enter a valid public GitHub repository URL.");
      return;
    }

    setLoading(true);

    try {
      const response = await fetch(`${API_BASE}/analyze`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          repo_url: url,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(
          data.detail || "Repository analysis failed."
        );
      }

      setAnalysis(data);
      setRepoUrl(url);
      setExpandedFolders({});
      setFileSearch("");
      setActivePage("overview");

    } catch (err) {
      setError(
        err.message ||
        "Unable to connect to FastAPI. Make sure the backend is running."
      );
    } finally {
      setLoading(false);
    }
  };

  const renderRepositoryForm = () => (
    <section className="repository-box">
      <div className="section-heading">
        <div>
          <h3>
            {analysis
              ? "Analyse another repository"
              : "Connect a Repository"}
          </h3>

          <p>
            Enter a public GitHub URL. The results will be available
            across all workspace sections.
          </p>
        </div>

        <span className="repo-icon">⌘</span>
      </div>

      <form className="repository-input" onSubmit={handleAnalyze}>
        <span className="github-icon">⌘</span>

        <input
          type="url"
          value={repoUrl}
          onChange={(e) => setRepoUrl(e.target.value)}
          placeholder="https://github.com/username/repository"
          aria-label="GitHub repository URL"
        />

        <button type="submit" disabled={loading}>
          {loading ? "Analysing..." : "Analyse Repository ↗"}
        </button>
      </form>

      {error && (
        <p className="repo-error" role="alert">
          {error}
        </p>
      )}

      <p className="repository-hint">
        ⓘ Public GitHub repositories are supported by the current
        analysis endpoint.
      </p>
    </section>
  );

  const noRepo = (feature) => (
    <div className="empty-state-panel">
      <div className="empty-icon">⌘</div>

      <h3>No repository selected</h3>

      <p>
        Connect a GitHub repository first. {feature} will then show
        information for that repository.
      </p>

      <button
        className="primary-action"
        onClick={() => setActivePage("overview")}
      >
        Connect repository
      </button>
    </div>
  );

  const repoStrip = () =>
    analysis && (
      <div className="connected-repo-strip">
        <span className="status-dot" />

        <div>
          <small>ACTIVE REPOSITORY</small>
          <strong>{analysis.repo_url || repoUrl}</strong>
        </div>

        <button onClick={() => setActivePage("overview")}>
          Change repository
        </button>
      </div>
    );

  const renderOverview = () => (
    <>
      <section className="studio-welcome">
        <div>
          <p className="welcome-label">NEURODEPLOY STUDIO</p>

          <h1>
            {analysis
              ? "Your repository workspace"
              : "Welcome to your workspace."}
          </h1>

          <p>
            {analysis
              ? "Your repository has been analysed. Choose any section to explore the same repository."
              : "Connect a GitHub repository once, then explore its analysis from the sidebar."}
          </p>
        </div>
      </section>

      {renderRepositoryForm()}

      {analysis && (
        <>
          {repoStrip()}

          <section className="studio-stats">
            <div className="stat-card">
              <div className="stat-icon purple">⌘</div>
              <div>
                <h3>
                  {analysis.total_files ?? fileStructure.length}
                </h3>
                <p>Total files</p>
              </div>
            </div>

            <div className="stat-card">
              <div className="stat-icon pink">✦</div>
              <div>
                <h3>{analysis.main_language || "—"}</h3>
                <p>Main language</p>
              </div>
            </div>

            <div className="stat-card">
              <div className="stat-icon blue">◇</div>
              <div>
                <h3>
                  {analysis.health_score ?? "—"}
                  {analysis.health_score != null ? "/100" : ""}
                </h3>
                <p>Repository health</p>
              </div>
            </div>
          </section>

          <section className="analysis-results">
            <h3>Repository snapshot</h3>

            <div className="summary-grid">
              <StatCard
                label="Project type"
                value={analysis.project_type || "Not detected"}
              />

              <StatCard
                label="Dependencies"
                value={dependencies.length}
              />

              <StatCard
                label="Technologies"
                value={analysis.technologies?.length || 0}
              />

              <StatCard
                label="Important files"
                value={analysis.important_files?.length || 0}
              />
            </div>

            {analysis.repository_summary && (
              <div className="repository-description">
                <strong>What this repository is about</strong>

                <ReactMarkdown>
                  {analysis.repository_summary}
                </ReactMarkdown>
              </div>
            )}

            <div className="overview-feature-section">
              <div className="recent-heading">
                <h3>Explore this repository</h3>
                <p>
                  Choose a section to see more details about the active
                  repository.
                </p>
              </div>

              <div className="studio-feature-grid">
                {NAVIGATION.filter(
                  (item) => item.id !== "overview"
                ).map((item) => (
                  <button
                    className="studio-card studio-card-button"
                    key={item.id}
                    onClick={() => setActivePage(item.id)}
                  >
                    <div className="card-top">
                      <div className="feature-icon">
                        {item.icon}
                      </div>
                    </div>

                    <h3>{item.label}</h3>

                    <p>{PAGE_DETAILS[item.id][1]}</p>

                    <span className="card-link">
                      Explore repository ↗
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </section>
        </>
      )}

      {!analysis && (
        <div className="empty-activity">
          <div className="empty-icon">⌘</div>
          <h4>No repository analysed yet</h4>
          <p>
            After analysis, repository information will appear here
            and in the sidebar sections.
          </p>
        </div>
      )}
    </>
  );

  const renderAnalysis = () =>
    !analysis ? (
      noRepo("Repository Analysis")
    ) : (
      <section className="analysis-results">
        {repoStrip()}

        <h3>Repository Analysis Results</h3>

        <div className="summary-grid">
          <StatCard
            label="Total files"
            value={analysis.total_files ?? fileStructure.length}
          />

          <StatCard
            label="Main language"
            value={analysis.main_language || "Not detected"}
          />

          <StatCard
            label="Project type"
            value={analysis.project_type || "Not detected"}
          />

          <div className="summary-card health-card">
            <span>Repository health</span>

            <div
              className="health-circle"
              style={{
                "--score": analysis.health_score || 0,
              }}
            >
              <strong>{analysis.health_score ?? 0}</strong>
              <small>/100</small>
            </div>
          </div>
        </div>

        {analysis.repository_summary && (
          <div className="repository-description">
            <strong>Repository summary</strong>

            <ReactMarkdown>
              {analysis.repository_summary}
            </ReactMarkdown>
          </div>
        )}

        <h4>Important Project Files</h4>

        {analysis.important_files?.length ? (
          <div className="file-list">
            {analysis.important_files.map((f, i) => (
              <div className="file-item" key={`${f}-${i}`}>
                📄 {f}
              </div>
            ))}
          </div>
        ) : (
          <p>No important project files detected.</p>
        )}

        <h4>Repository Insights</h4>

        {analysis.repository_insights?.length ? (
          <div className="file-list">
            {analysis.repository_insights.map((item, i) => (
              <div
                className="file-item"
                key={`${item.file}-${i}`}
              >
                <strong>{item.file}</strong>
                <p>{item.description}</p>
              </div>
            ))}
          </div>
        ) : (
          <p>No repository insights available.</p>
        )}

        <h4>Programming Languages / File Types</h4>

        <div className="language-list">
          {Object.entries(analysis.languages || {}).map(
            ([lang, count]) => (
              <div className="language-item" key={lang}>
                <span>{lang}</span>
                <span>{count} files</span>
              </div>
            )
          )}
        </div>

        <h4>Detected Technology Stack</h4>

        <div className="language-list">
          {(analysis.technologies || []).map((tech) => (
            <div className="language-item" key={tech}>
              <span>{tech}</span>
            </div>
          ))}
        </div>
      </section>
    );

  const renderExplorer = () =>
    !analysis ? (
      noRepo("Code Explorer")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">SOURCE STRUCTURE</p>
            <h1>Code Explorer</h1>
            <p>
              Browse the file paths returned by the analysis of this
              repository.
            </p>
          </div>
        </div>

        {repoStrip()}

        <input
          className="studio-search-input"
          value={fileSearch}
          onChange={(e) => setFileSearch(e.target.value)}
          placeholder="Search file paths..."
        />

        <div className="explorer-columns">
          <div className="feature-status-panel">
            <h3>Repository file tree</h3>

            {fileStructure.length ? (
              <div className="file-tree">
                {renderFileTree(fileTree)}
              </div>
            ) : (
              <p>No file structure was returned by the backend.</p>
            )}
          </div>

          <div className="feature-status-panel">
            <h3>Matching files ({filteredFiles.length})</h3>

            <div className="file-list">
              {filteredFiles.slice(0, 150).map((file) => (
                <div className="file-item" key={file}>
                  📄 {file}
                </div>
              ))}
            </div>

            {filteredFiles.length > 150 && (
              <p>Showing first 150 matches.</p>
            )}
          </div>
        </div>

        <p className="feature-status-note">
          The current /analyze response provides file paths, not file
          contents. Opening source-code contents requires a separate
          backend endpoint.
        </p>
      </section>
    );

  const renderDependencies = () =>
    !analysis ? (
      noRepo("Dependency Graph")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">PROJECT LIBRARIES</p>
            <h1>Dependency Graph</h1>
            <p>Dependencies detected in the active repository.</p>
          </div>
        </div>

        {repoStrip()}

        <div className="summary-grid">
          <StatCard
            label="Total dependencies"
            value={dependencies.length}
          />

          <StatCard
            label="Production"
            value={productionDeps.length}
          />

          <StatCard
            label="Development"
            value={developmentDeps.length}
          />

          <StatCard
            label="Dependency files"
            value={[
              ...new Set(
                dependencies.map((d) => d.source).filter(Boolean)
              ),
            ].length}
          />
        </div>

        {dependencies.length ? (
          <div className="feature-status-panel">
            <h3>Detected dependencies</h3>

            <div className="file-list">
              {dependencies.map((dep, i) => (
                <div
                  className="file-item"
                  key={`${dep.name}-${i}`}
                >
                  <strong>{dep.name}</strong>

                  <span>
                    {" "}
                    — {dep.version || "Version not specified"}
                  </span>

                  <small>
                    {dep.category || "Other"} · Source:{" "}
                    {dep.source || "Unknown"}
                  </small>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="feature-status-panel">
            <h3>No dependencies detected</h3>
            <p>
              The current backend did not return dependencies for
              this repository.
            </p>
          </div>
        )}

        <p className="feature-status-note">
          This view lists detected dependencies. A visual
          module-to-module graph requires import/dependency
          relationship data from the backend.
        </p>
      </section>
    );

  const renderRepoMind = () =>
    !analysis ? (
      noRepo("RepoMind AI")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">REPOSITORY INTELLIGENCE</p>
            <h1>RepoMind AI</h1>
            <p>
              Selected repository: {analysis.repo_url || repoUrl}
            </p>
          </div>
        </div>

        {repoStrip()}

        <div className="feature-status-panel">
          <h3>Ask questions about this codebase</h3>

          <p>Examples:</p>

          <ul>
            <li>What is the main purpose of this project?</li>
            <li>Which technologies and dependencies does it use?</li>
            <li>Which important files should I understand first?</li>
          </ul>

          <p className="feature-status-note">
            The current frontend analysis response contains
            repository metadata and a README summary. To provide
            code-grounded AI answers, this page must call the
            RepoMind indexing and question-answering endpoints.
            It will not generate fake AI answers.
          </p>
        </div>

        <div className="repository-description">
          <strong>Available repository context</strong>

          <p>
            {analysis.repository_summary ||
              "No repository summary was returned."}
          </p>

          <p>
            <strong>Main language:</strong>{" "}
            {analysis.main_language || "Not detected"}
          </p>

          <p>
            <strong>Technologies:</strong>{" "}
            {(analysis.technologies || []).join(", ") ||
              "None detected"}
          </p>
        </div>
      </section>
    );

  const renderPreview = () =>
    !analysis ? (
      noRepo("Live Preview")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">LOCAL APPLICATION</p>
            <h1>Live Preview</h1>
            <p>Preview workspace for the active repository.</p>
          </div>
        </div>

        {repoStrip()}

        <div className="feature-status-panel">
          <h3>Repository launch information</h3>

          <div className="summary-grid">
            <StatCard
              label="Project type"
              value={analysis.project_type || "Not detected"}
            />

            <StatCard
              label="Detected stack"
              value={
                (analysis.technologies || [])
                  .slice(0, 3)
                  .join(", ") || "Not detected"
              }
            />
          </div>

          <p className="feature-status-note">
            The /analyze endpoint does not launch an application
            or return a preview URL. Connect the deployment
            launch/status endpoints to enable starting and
            stopping this repository here.
          </p>
        </div>
      </section>
    );

  const renderTelemetry = () =>
    !analysis ? (
      noRepo("Telemetry & Logs")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">RUNTIME OBSERVABILITY</p>
            <h1>Telemetry & Logs</h1>
            <p>Runtime details for the active repository.</p>
          </div>
        </div>

        {repoStrip()}

        <div className="feature-status-panel">
          <h3>Runtime status</h3>

          <p>
            No runtime session data is included in the repository
            analysis response.
          </p>

          <p className="feature-status-note">
            Launch the repository through the deployment service
            first. Then connect its status and log endpoints here
            to display process state, readiness, and logs.
          </p>
        </div>
      </section>
    );

  const renderDoctor = () => {
    if (!analysis) return noRepo("AI Doctor");

    const important = analysis.important_files || [];

    const checks = [
      {
        title: "README file",
        ok: Boolean(
          analysis.readme ||
          important.some((f) => /readme/i.test(f))
        ),
        note: "Checks whether project documentation was detected.",
      },
      {
        title: "Dependency information",
        ok: dependencies.length > 0,
        note: "Checks whether dependencies were extracted.",
      },
      {
        title: "Project structure",
        ok: fileStructure.length > 0,
        note: "Checks whether repository file paths were returned.",
      },
      {
        title: "Technology detection",
        ok: Boolean(analysis.technologies?.length),
        note: "Checks whether any technologies were identified.",
      },
    ];

    return (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">REPOSITORY DIAGNOSTICS</p>
            <h1>AI Doctor</h1>
            <p>
              Basic checks based on the analysis of the active
              repository.
            </p>
          </div>
        </div>

        {repoStrip()}

        <div className="feature-status-panel">
          <h3>Repository checks</h3>

          {checks.map((check) => (
            <div className="file-item" key={check.title}>
              <strong>
                {check.ok ? "✓" : "!"} {check.title}
              </strong>

              <p>
                {check.ok
                  ? "Detected"
                  : "Not detected in analysis response"}{" "}
                — {check.note}
              </p>
            </div>
          ))}

          <p className="feature-status-note">
            These are basic metadata checks, not a full security
            scan or AI diagnosis. Runtime troubleshooting requires
            deployment logs; vulnerability scanning requires a
            dedicated scanner.
          </p>
        </div>
      </section>
    );
  };

  const renderReadme = () =>
    !analysis ? (
      noRepo("README Generator")
    ) : (
      <section className="tool-page-content">
        <div className="tool-hero">
          <div>
            <p className="welcome-label">PROJECT DOCUMENTATION</p>
            <h1>README Generator</h1>
            <p>
              Documentation currently available for the active
              repository.
            </p>
          </div>
        </div>

        {repoStrip()}

        <div className="feature-status-panel">
          <h3>Detected README</h3>

          {analysis.readme ? (
            <div className="readme-preview">
              <ReactMarkdown>
                {analysis.readme}
              </ReactMarkdown>
            </div>
          ) : (
            <p>
              This repository did not contain a README in the
              analysis response.
            </p>
          )}
        </div>

        <div className="repository-description">
          <strong>Repository details available for documentation</strong>

          <p>
            <strong>Project type:</strong>{" "}
            {analysis.project_type || "Not detected"}
          </p>

          <p>
            <strong>Main language:</strong>{" "}
            {analysis.main_language || "Not detected"}
          </p>

          <p>
            <strong>Technologies:</strong>{" "}
            {(analysis.technologies || []).join(", ") ||
              "None detected"}
          </p>

          <p>
            <strong>Dependencies detected:</strong>{" "}
            {dependencies.length}
          </p>
        </div>

        <p className="feature-status-note">
          This page displays the README found by /analyze.
          AI-generated README creation requires connecting the
          documentation-generation endpoint.
        </p>
      </section>
    );

  const renderActivePage = () => {
    if (activePage === "overview") return renderOverview();
    if (activePage === "analysis") return renderAnalysis();
    if (activePage === "explorer") return renderExplorer();
    if (activePage === "repomind") return renderRepoMind();
    if (activePage === "dependencies") return renderDependencies();
    if (activePage === "preview") return renderPreview();
    if (activePage === "telemetry") return renderTelemetry();
    if (activePage === "doctor") return renderDoctor();
    if (activePage === "readme") return renderReadme();

    return renderOverview();
  };

  return (
    <div className="studio-page">
      <aside className="studio-sidebar">
        <div className="studio-logo">
          <div className="logo-box">N</div>

          <span>
            Neuro<span className="purple-text">Deploy</span>
          </span>
        </div>

        <nav
          className="studio-navigation"
          aria-label="Studio navigation"
        >
          {["WORKSPACE", "INTELLIGENCE", "DEPLOYMENT", "TOOLS"].map(
            (group) => (
              <div className="sidebar-section" key={group}>
                <p className="sidebar-label">{group}</p>

                {NAVIGATION.filter(
                  (item) => item.group === group
                ).map((item) => (
                  <button
                    type="button"
                    key={item.id}
                    className={`sidebar-item ${activePage === item.id ? "active" : ""
                      }`}
                    onClick={() => setActivePage(item.id)}
                    aria-current={
                      activePage === item.id ? "page" : undefined
                    }
                  >
                    <span>{item.icon}</span>
                    {item.label}
                  </button>
                ))}
              </div>
            )
          )}
        </nav>

        <div className="sidebar-bottom">
          <div className="user-profile">
            <div className="user-avatar">U</div>

            <div>
              <strong>Developer</strong>
              <small>Local Workspace</small>
            </div>
          </div>
        </div>
      </aside>

      <main className="studio-main">
        <header className="studio-topbar">
          <div>
            <span className="breadcrumb">
              Workspace / {activeItem.label}
            </span>

            <h2>{activeItem.label}</h2>
          </div>

          <div className="system-status">
            <span className="status-dot" />
            {analysis
              ? "Repository connected"
              : "Waiting for repository"}
          </div>
        </header>

        {renderActivePage()}

        <footer className="studio-footer">
          <span>NeuroDeploy Studio</span>
          <span>One repository · Multiple analysis views</span>
        </footer>
      </main>
    </div>
  );
}

export default Studio;