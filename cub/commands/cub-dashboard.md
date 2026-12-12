---
description: Open the CUB web dashboard for a database
argument-hint: [db_path] [--port PORT]
allowed-tools: Bash
---

# CUB Dashboard

Launch the local CUB web dashboard for the specified database.

## Inputs

Parse `$ARGUMENTS`:

- First token (optional): path to the CUB database. If empty, use `cub.db` in the current working directory.
- `--port PORT` (optional): port to listen on (default: 8000).

## Procedure

Run:

```
!cub dashboard --db <db> --port <port>
```

This starts a local FastAPI/uvicorn web server. Open `http://127.0.0.1:<port>` in a browser to view jobs, iterations, principles, and probes. Stop the server with Ctrl-C.

Note: if you only need a text summary without starting a server, use `/cub-status` instead.
