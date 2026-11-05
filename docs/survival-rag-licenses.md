# License and provenance review, 2026-11-05

The adapted Survival-LLM code is pinned to [7d1fe29cddfbdf8ab39bd70f6ce1f7d6209c7e1c](https://github.com/anonnerdfrenzy/survival-llm/tree/7d1fe29cddfbdf8ab39bd70f6ce1f7d6209c7e1c). Its MIT copyright and permission notice are retained in full at `ops/rag/vendor/survival-llm.LICENSE`. `vendor/upstream.json` records inspected source hashes; `survival.py` identifies the adapted `_snippet` algorithm and ARGUS modifications. The adapted snippet and orchestration use Python standard-library modules.

Upstream components inspected but not bundled or executed by the cloud adapter:

| Component | Declared license | Treatment |
| --- | --- | --- |
| [pywebview](https://pypi.org/project/pywebview/) | BSD-3-Clause | Desktop UI excluded |
| [pypdf](https://pypi.org/project/pypdf/) | BSD-3-Clause | `myfiles.py` PDF ingestion excluded |
| [truststore](https://pypi.org/project/truststore/) | MIT | Desktop trust-store integration excluded |
| [Ollama](https://github.com/ollama/ollama/blob/main/LICENSE) | MIT | Local model runner excluded; model weights have their own licenses |
| [lxml](https://pypi.org/project/lxml/) | BSD-3-Clause | Upstream library build excluded |
| [trafilatura](https://pypi.org/project/trafilatura/) | Apache-2.0 for current versions; pre-1.8 GPLv3+ | Upstream library build excluded |
| [python-libzim](https://pypi.org/project/libzim/) | GPL-3.0-or-later | ZIM reader and library build excluded |

Upstream `SOURCES.md` separately identifies dataset licenses, including CC BY-SA and non-commercial material. The survival dataset is not downloaded, indexed, or redistributed; MIT licensing of the application is not treated as licensing its source articles. ARGUS retrieval uses the existing project archive and preserves source links.

The cloud image reuses the repository's pinned Google client/auth dependencies (Apache-2.0), adds psycopg 3.3.8 (LGPLv3), Waitress 3.0.2 (ZPL-2.1) and tzdata 2025.2 (Apache-2.0 package, IANA timezone data). Installed wheels retain their distribution metadata/license files. The Docker image has not yet been built successfully on CI because the account blocked the runner before execution; a complete container SBOM/transitive-license review is therefore not claimed here.
