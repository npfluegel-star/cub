# CUB — Cowork Quickstart (Non-Technical)

Welcome. This guide walks you through getting CUB running in Claude Cowork — no coding, no terminal, no git required.

---

## What CUB does for you

CUB is a project manager that lives inside your Claude session. You give it a folder of notes or documents, tell it your goal, and it produces written file artifacts (memos, summaries, analysis notes) that you review. **CUB only reads your files — it never sends anything or writes to your systems.**

---

## Part 1 — One-time setup (5 minutes)

Do this once, the first time you use CUB.

**Step 1: Install the CUB plugin from the marketplace.**

In Claude Cowork, open the plugin manager and add `npfluegel-star/cub` as a marketplace source, then install the `cub` plugin. You should see `cub` appear in your installed plugins list.

**Step 2: Run `/cub-setup`.**

In your Cowork session, type:

```
/cub-setup
```

This installs the CUB command-line tool from a bundled file that ships inside the plugin — no internet needed, no git required. It runs entirely offline.

**Step 3: Check that everything is ready.**

`/cub-setup` finishes by running a health check automatically. You will see a READY verdict if all is well. If you see NOT READY, run:

```
cub doctor
```

It tells you in plain words what is missing and how to fix it.

---

## Part 2 — Daily use in Cowork

**Step 1: Point CUB at a folder of your notes or documents.**

In Claude Cowork, open a session and set your working folder to the folder that holds the notes, documents, or research you want CUB to work on. This is a plain folder — no git, no special setup.

**Step 2: Start a knowledge-work program.**

Tell CUB what you want it to do:

```
/cub-program --kind cowork "Summarise the key themes across the research notes in this folder"
```

Use `--kind cowork` for all knowledge-work tasks (research, writing, diligence, document review). CUB will read your files and work on them.

**Step 3: Check in anytime with `/cub-briefing`.**

When you want to know what CUB is working on, what needs your attention, or what comes next, run:

```
/cub-briefing
```

**Important:** in Cowork, the briefing does not pop up automatically. You invoke it yourself whenever you want an update. Think of it as asking "what's on your plate right now?"

---

## What you will get

- **File artifacts** — CUB writes output files (memos, notes, summaries) into your folder. You review them at your own pace.
- **Read-only** — CUB never sends emails, never posts to external systems, and never modifies files you did not ask it to touch.
- **Large outputs** — if CUB produces a very large document, the diff view in Cowork may show a truncated preview. The full file is still there in your folder.

---

## If something goes wrong

Run:

```
cub doctor
```

or run `/cub-setup` again. Both give you a plain-English verdict (READY or NOT READY) and tell you exactly what the issue is.

You do not need to understand the technical details — just copy and paste the output and share it with your contact.

---

## Quick reference

| What you want to do | What to type |
|---|---|
| First-time install | `/cub-setup` |
| Check health | `cub doctor` or `/cub-setup` |
| Start a knowledge-work task | `/cub-program --kind cowork "your goal"` |
| See what's next / what needs you | `/cub-briefing` |

---

*For the full install reference including Claude Code and developer options, see [INSTALL.md](../INSTALL.md).*
*To verify the setup in a real Cowork session before handoff, see [docs/COWORK-SMOKETEST.md](COWORK-SMOKETEST.md).*
