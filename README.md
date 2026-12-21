# dev_year_wrapped

## What it makes

This kit makes a "year in code" page for one developer. An agent follows `SKILL.md`. The kit collects your own activity from GitLab and GitHub, your local git clones and your Claude Code prompt history. It then builds `wrapped.html`, a page of story cards. The cards show active days, contributions, a heat map, MRs, commits, lines, top repos, file types and records.

## Requirements

- Python 3.8 or later, and `git`. The scripts use the standard library only. They need no `pip` package.
- A login in at least one of `glab` and `gh`.
- A Chrome or Chromium browser (`google-chrome`, `chromium`, `chromium-browser`, or Google Chrome on macOS) for the card check. Without a browser, the agent does not check the cards as images.

The agent installs a missing `python3`, `git`, `glab` or `gh` with `apt-get`, `snap` or `brew`. It tells you first what it installs. It asks before it installs `glab` or `gh` for a host type that you do not use yet. It does not install a browser. It never logs in for you and never asks for a token.

## How to use it

1. Clone this repository.
2. Give your agent this prompt:

```text
Follow dev_year_wrapped/SKILL.md and make my developer year.
```

## What the agent does

1. It checks which GitLab hosts and which GitHub account you are logged in to.
2. It asks you for the date range, the folders to leave out, the use of the prompt history and the output folder. The collector leaves out the prompts and the local git clones whose path contains a folder text (`--exclude-path TEXT`).
3. It runs `lib/collect.py`. The collector skips a host that does not answer and reports the reason.
4. It writes a story from the counted data and runs `lib/wrapped.py` to build the page.
5. It renders each card to a PNG, checks the images and reports the results to you.
6. It renders the summary poster to `poster.png` and `poster_safe.png` (1080x1920) to share. `poster_safe.png` holds no project names.

## What it reads, and privacy

- It reads the GitLab hosts and the GitHub account that you are logged in to, your local git clones and your Claude Code prompt history.
- The option `--no-prompts` turns off the prompt history.
- The collector does not send your prompts to a service. By default, `digest.md` holds only counts and topics of your prompts. With `--prompt-samples`, it also holds short samples of your prompts. The agent reads the digest to write the story. If the agent is a hosted model, the samples go to the model provider. Use `--no-prompts` to keep them out of the digest.
- The page, the data and the digest stay in the output folder on your machine.
- The page has no links and loads nothing from the network.
- Do not share the `cache/` folder in the output folder. It holds raw API replies.
- The page can show the names of client projects. You decide who sees it.

## Limits

- Only GitLab and GitHub hosts are read. For other host types, only the commits in your local clones count.
- Uncommitted work does not count.
- Automatic commits under your account do not count. The collector knows the titles of pre-commit updates, for example "Bump version of pre-commit hooks". Add more titles with `--auto-title REGEX`.
- Lines come only from your local clones.

## Files

- `SKILL.md`: the steps that the agent follows.
- `story.schema.md`: the rules for `story.json`, the story text of the page.
- `lib/collect.py`: the collector. It writes `data.json` and `digest.md`.
- `lib/wrapped.py`: the generator. It builds `wrapped.html` from `data.json` and `story.json`.
