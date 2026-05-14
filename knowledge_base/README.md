# Local RAG Knowledge Base

This directory is reserved for the local ChromaDB index used by COMSOL Multiphysics MCP.

The prebuilt database is intentionally not tracked in normal Git history:

- it is generated from public COMSOL module manuals/tutorials used by this project;
- the current local database is larger than 1 GB, including a `chroma.sqlite3` file larger than GitHub's normal Git file limit;
- large binary/data assets are easier to share as GitHub Release assets or through external dataset hosting.

Recommended data assets:

- `comsol-docs-pdf.zip`: the source PDF directory;
- `comsol-rag-knowledge-base.zip`: the generated ChromaDB directory;
- `SHA256SUMS.txt`: checksums for verifying downloads.

Create those assets from the repository root:

```powershell
./scripts/package_release_assets.ps1
```

To build your own local database, place authorized COMSOL PDF documentation under `../pdf/` or provide a cleaned `rag_embedding_package`, then run:

```powershell
python ./scripts/build_knowledge_base.py --rebuild
```

or:

```powershell
python ./scripts/build_knowledge_base.py --rebuild --from-package <rag_embedding_package>
```

The checked-in `manifest.example.json` documents the shape and scale of the author's local build without putting the large database into Git history.
