# shx: AI-Assisted Terminal & Shell Command Assistant

`shx` is an AI-assisted command-line assistant built with Python, Typer, and Rich. It translates natural language into verified shell commands (Bash/Zsh), checks command safety before execution using AST parsing and heuristic guardrails (e.g. blocking fork bombs, recursive root wipe, accidental permission changes), simulates destructive blast radius before running, and recalls repeated queries in under 5ms with zero API tokens.

---

## Key Features

1. **Natural Language to Shell Translation**:
   - Environment-aware command synthesis (adapts to macOS BSD vs Linux GNU tools, architecture, active shell, directory context, git status).
   - Fast multi-provider support: **Google Gemini**, **OpenAI**, **Groq**, and **Ollama / Local LLMs**.
   - **Micro-Prompt Architecture**: Lightweight prompts (< 50 tokens system prompt) to minimize latency and token consumption by > 80%.

2. **Instant Semantic Cache (< 5ms Offline Recall)**:
   - Local SQLite cache (`~/.config/shx/cache.sqlite`) with WAL mode.
   - Repeated or semantically matching queries return in **< 5ms with 0 API tokens** and zero internet required.
   - Intelligent multi-level matching: exact normalized lookup, stemmed token keys, and Jaccard semantic similarity.

3. **Command Bookmarks (`shx save` & `shx bookmarks`)**:
   - Bookmark long or complex commands under easy-to-remember aliases: `shx save "video-compress"`.
   - Automatically bookmarks your last executed command or saves custom commands directly.
   - Instant zero-latency recall via `shx run <alias>` or `shx <alias>`.

4. **One-Click Native Shell Alias & Library (`[Al]ias`, `shx aliases`, `shx unalias`)**:
   - Save any synthesized command permanently as a native shell alias in `~/.zshrc` or `~/.bashrc`.
   - Run it directly anywhere in your terminal forever without even typing `shx`!
   - Inspect your entire alias library anytime via `shx aliases` (or `shx alias`).
   - Remove aliases cleanly with `shx unalias <name>`.

5. **"Blast Radius" Dry-Run Simulator (`[S]imulate`)**:
   - Preview destructive commands before touching anything on disk or in memory.
   - **`find ... -delete` / `-exec rm`**: safely inspects and lists all matching files before deletion.
   - **`pkill` / `killall`**: queries live processes via `pgrep` to display matching PIDs and process names.
   - **`rm` / `rm -rf`**: expands file globs, measures recursive directory sizes, and detects critical system files.
   - **`git clean`**: dry-runs `git clean -n -d` to report untracked files before deletion.

6. **AST-Based Safety Guardrails (`bashlex`)**:
   - Parses commands into an Abstract Syntax Tree (AST) before execution.
   - Blocks **Critical** threats (e.g., `rm -rf /`, `rm -rf /*`, `:(){ :|:& };:`, raw disk writes like `dd of=/dev/sda`, `chmod -R 777 /var`).
   - Warns on **Dangerous** patterns (e.g., `curl ... | bash`, `git reset --hard`, `sudo`, `kill -9`).

7. **Auto-Repair Failed Commands (`shx fix` / `shx !`)**:
   - Instantly diagnoses terminal failures (git conflicts, permission issues, port conflicts, syntax errors).
   - Shell hook auto-captures the last failed command, exit code, and terminal error context.
   - Synthesizes and pre-validates the exact fix before interactive execution.

8. **Cryptic Flags Explainer**:
   - High-speed offline knowledge base for notoriously cryptic Unix utilities: `tar`, `find`, `rsync`, `chmod`, `curl`, `awk`, `sed`, `grep`, `xargs`, `lsof`, `ps`.
   - AI-powered deep explainer for complex shell pipelines and terminal error messages.

9. **Smart Git Supercharger (`shx commit` & `shx conflict`)**:
   - **`shx commit`**: Synthesizes clean Conventional Commit messages (`feat(scope): ...`) with explanatory bullet points from `git diff --staged`.
   - **`shx conflict`**: Scans unresolved merge conflicts, explains what each branch intended, and synthesizes clean, harmonized resolution code without conflict markers.

9. **Seamless Shell Integration**:
   - One-click setup (`shx setup` or `eval "$(shx init zsh)"`).
   - Enables seamless child-to-parent directory navigation (`cd`) and environment changes (`export`).

---

## Installation

### Option 1: Global Install with `pipx` (Recommended)
[`pipx`](https://pypa.github.io/pipx/) installs CLI tools in isolated environments while making them globally accessible across your entire system:

```bash
# Install via PyPI
pipx install shx-cli

# Or install directly from GitHub
pipx install git+https://github.com/Fr0xy0p/Shx.git
```

### Option 2: Standard pip Install
```bash
pip install shx-cli

# Or directly from GitHub
pip install git+https://github.com/Fr0xy0p/Shx.git
```

### Option 3: Local Development
```bash
# Clone and navigate to workspace
git clone https://github.com/Fr0xy0p/Shx.git
cd Shx

# Setup virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install in editable mode
pip install -e .
```

---

## Updating to the Latest Version

If you already have `shx` installed and want to update to the latest release:

```bash
# If installed via pipx:
pipx upgrade shx-cli
# Or if installed from GitHub via pipx:
pipx install --force git+https://github.com/Fr0xy0p/Shx.git

# If installed via standard pip:
pip install --upgrade shx-cli
# Or if installed from GitHub via pip:
pip install --upgrade git+https://github.com/Fr0xy0p/Shx.git

# If running from a local git clone:
git pull origin main
pip install -e .
```

Verify your installed version:
```bash
shx --version
```

### Troubleshooting: `shx: command not found`

If your terminal says `shx: command not found` after installing:
- **With `pipx`**: Run `pipx ensurepath` to add `~/.local/bin` to your shell's `$PATH`, then restart your terminal.
- **With `pip`**: Ensure Python's user bin directory (`~/.local/bin` or `~/Library/Python/3.x/bin`) is in your `$PATH`.
- **With a local venv**: Ensure your virtual environment is active (`source .venv/bin/activate`), or symlink the executable globally:
  ```bash
  ln -sf $(pwd)/.venv/bin/shx ~/.local/bin/shx
  ```

---

## Shell Integration (Directory Navigation & Environment Changes)

In Unix and macOS, an external command-line program runs as a child process and cannot alter the parent terminal's working directory (`cd`) or environment (`export`) directly. 

To enable seamless terminal navigation when running `shx "navigate into folder"`:
```bash
# One-click setup (adds integration to ~/.zshrc or ~/.bashrc)
shx setup

# Or manually add to ~/.zshrc:
eval "$(shx init zsh)"
```
Then run `source ~/.zshrc` (or restart your terminal). Now executing `cd` commands inside `shx` will navigate your terminal directly into that directory!

---

## Configuration

> [!IMPORTANT]
> **Bring Your Own API Key**: `shx` does not bundle private API keys. To generate commands using cloud providers, you must supply your own API key for **Google Gemini**, **Groq**, or **OpenAI**. 
>
> If you prefer not to use an API key, you can run `shx` completely free and offline by pointing it to **Ollama** with local models.

Set your preferred provider and API keys:

```bash
# Configure interactively (guided prompt)
shx config

# View current settings and API key status
shx config --show

# Configure Groq directly
shx config --provider groq
shx config --set-key groq="gsk_your_groq_api_key_here"

# Configure Google Gemini
shx config --provider gemini
shx config --set-key gemini="AIzaSy..."

# Configure OpenAI
shx config --provider openai
shx config --set-key openai="sk-..."

# Configure custom model
shx config --model "gemini-2.0-flash"

# Use local models via Ollama (no API key needed)
shx config --provider ollama
shx config --ollama-url "http://localhost:11434/v1"

# Adjust execution preferences
shx config --no-confirm          # Skip confirmation prompt on SAFE commands
shx config --auto-copy           # Automatically copy synthesized commands to clipboard
shx config --strict-safety       # Enforce strict AST blocking of critical threats

# Alternatively, export standard environment variables
export GROQ_API_KEY="gsk_..."
export GEMINI_API_KEY="AIzaSy..."
export OPENAI_API_KEY="sk-..."
```

---

## Interactive Action Menu

Whenever `shx` synthesizes or fixes a command, it displays a command card with safety badges, flag explanations, and an interactive prompt:

```text
[E]xecute | [S]imulate | [Al]ias | [C]opy | [Ex]plain | [M]odify | [A]bort (default: Execute): 
```

| Action | Key | Description |
| :--- | :---: | :--- |
| **Execute** | `E` / Enter | Runs the command immediately (or delegates `cd` to parent shell). |
| **Simulate** | `S` | Calculates the non-destructive **Blast Radius** without touching files or processes. |
| **Alias** | `Al` / `alias` | Appends a permanent native alias directly to `~/.zshrc` or `~/.bashrc`. |
| **Copy** | `C` | Copies the synthesized command to your system clipboard. |
| **Explain** | `Ex` / `X` | Renders a deep breakdown of cryptic flags and shell pipelines. |
| **Modify** | `M` | Allows you to edit the command in-place before execution. |
| **Abort** | `A` / `Q` | Aborts execution safely. |

---

## Usage Guide

### 1. Translate Natural Language to Shell Commands
```bash
shx "find all files modified in the last 24 hours larger than 50MB"
shx "convert all png images to webp in this directory"
shx "show top 5 memory consuming processes"
```

### 2. Instant Semantic Cache (< 5ms Offline Recall)
Repeated or semantically matching queries return instantly with **0 API calls** and zero internet required:
```bash
# First run: synthesized via LLM and cached
shx "convert video to webm"

# Second run (or semantic variation): instant < 5ms recall!
shx "convert all my videos to webm please"
# -> Tip: ⚡ Instant Cache Hit (< 5ms offline recall • 0 tokens)
```

View cache efficiency and metrics:
```bash
# Check cache statistics
shx cache

# Clear cached queries (preserves bookmarks)
shx cache --clear
```

### 3. Command Bookmarks (`shx save` & `shx bookmarks`)
Save frequently used or complex commands under a memorable short alias:
```bash
# Bookmark your last executed command:
shx "squash last 3 commits into one"
shx save "squash-3"

# Or bookmark an explicit command:
shx save "video-compress" "ffmpeg -i in.mp4 -c:v libvpx-vp9 -b:v 1M out.webm"

# Recall anytime with zero latency:
shx run video-compress
# or directly:
shx video-compress

# List all saved bookmarks:
shx bookmarks
```

### 4. One-Click Native Shell Alias & Library (`[Al]ias`, `shx alias`, `shx aliases`, `shx unalias`)
Turn any synthesized command into a permanent native command in your shell without manually opening `~/.zshrc` or `~/.bashrc`:

**Method A: Save directly from the command card**
```text
[E]xecute | [S]imulate | [Al]ias | [C]opy | [Ex]plain | [M]odify | [A]bort: al
Enter alias name: my-docker-clean
✔ Permanently added alias 'my-docker-clean' to ~/.zshrc
```

**Method B: Create native aliases via CLI**
```bash
# Alias an explicit command
shx alias dclean "docker system prune -af --volumes"

# Or alias your last executed command
shx alias dclean
```

Now, in any terminal tab, simply run:
```bash
my-docker-clean
```
It runs directly at your native shell prompt like a built-in terminal utility.

#### Alias Library Viewer & Manager
If you forget what commands you assigned to which alias, inspect or delete them at any time:

```bash
# View all assigned shell aliases in a clean Rich table:
shx aliases
# (or simply: shx alias)

# Remove an alias when you no longer need it:
shx unalias my-docker-clean
# (or: shx alias -d my-docker-clean)
```

### 5. "Blast Radius" Dry-Run Simulator (`[S]imulate`)
When commands involve `rm`, `find -delete`, `pkill`, `git clean`, or `chmod -R`, press **`S`** at the prompt to inspect what will be affected before execution:

```text
▶ Blast Radius Dry-Run Simulation (find)
Target Command: find . -name "*.bak" -delete

┌──────────────────────────────┬──────────┬──────────┬────────────────┐
│ Target Path                  │ Type     │ Size     │ Status / Alert │
├──────────────────────────────┼──────────┼──────────┼────────────────┤
│ ./database_dump.bak          │ File     │ 14.1 MB  │ Safe to Touch  │
│ ./configs/settings.bak       │ File     │ 104.2 KB │ Safe to Touch  │
└──────────────────────────────┴──────────┴──────────┴────────────────┘

╭────────────────────────────────────────────────────────────────────────╮
│ Blast Radius: Affects: 2 files (0 system files) • Total size: 14.2 MB   │
╰────────────────────────────────────────────────────────────────────────╯

[E]xecute | [S]imulate | [C]opy | [Ex]plain | [M]odify | [A]bort (default: Execute): 
```
- **`find -delete`**: executes non-destructive query to list all target files.
- **`pkill` / `killall`**: queries live processes via `pgrep` to list matching PIDs and process names.
- **`rm ...` / `rm -rf`**: expands glob patterns, calculates cumulative sizes, and detects system files.
- **`git clean`**: dry-runs `git clean -n -d` to preview untracked files before deletion.

### 6. Auto-Repair Failed Commands (`shx fix` / `shx !`)
Instantly diagnose terminal failures and generate verified fixes:
```bash
# Auto-detect last failed command and error
shx fix

# Or use the instant shortcut
shx !

# Or fix an explicit command or error output
shx fix "git push origin main"
shx fix -e "OSError: [Errno 48] Address already in use"

# Pipe errors directly into shx fix
npm run build 2>&1 | shx fix
```

### 7. Audit Safety with AST Guardrails
Audit any command to inspect risk scores, violations, and whether it would be blocked:
```bash
# Critical threat check (blocked)
shx check "rm -rf /"
shx check ":(){ :|:& };:"
shx check "dd if=/dev/urandom of=/dev/sda"

# Dangerous pattern check (warns)
shx check "curl -sSL https://get.docker.com | bash"
shx check "git reset --hard HEAD~1"

# Safe read-only check
shx check "ls -lh /var/log"
```

### 8. Explain Cryptic Flags & Commands
```bash
# Explain flags (tar, rsync, find, etc.)
shx explain "tar -xzvf archive.tar.gz -C /opt"
shx explain "rsync -avzP --delete src/ dest/"

# Explain last executed command
shx explain --last

# Explain terminal error output
shx explain -e "Segmentation fault (core dumped)"
```

### 9. Smart Git Supercharger (`shx commit` & `shx conflict`)

#### A. Semantic Conventional Commits (`shx commit`)
Inspects staged git changes, recent repository commit conventions, and synthesizes a clean Conventional Commit message:

```bash
# Stage changes and generate commit message:
shx commit -a

# Or preview message without committing:
shx commit --dry-run

# Commit and automatically push to remote:
shx commit -a -p
```

```text
╭─── Proposed Commit Message ──────────────────────────────────────────╮
│ feat(cache): add sqlite wal mode and semantic token recall           │
│                                                                      │
│ • Enables WAL pragma for concurrent reads without db locking         │
│ • Adds token-based Jaccard similarity fallback                       │
╰──────────────────────────────────────────────────────────────────────╯

[C]ommit | [E]dit | [A]bort (default: Commit): c
✔ Committed successfully!
```

#### B. Git Merge Conflict Resolver (`shx conflict`)
Scans all files in the repository for merge conflict markers (`<<<<<<<`, `=======`, `>>>>>>>`), explains the intent of both branches, and proposes clean, reconciliatory code:

```bash
# Scan and resolve all conflicted files in the repository:
shx conflict

# Or resolve a specific conflicted file:
shx conflict src/app.py
```

```text
Merge Conflict 1/1: src/app.py (lines 12-20)

╭── Current (HEAD) ──────────────────╮ ╭── Incoming (feature-port) ────────╮
│ Intent: Configured default port    │ │ Intent: Updated port for staging   │
│                                    │ │                                    │
│ return 'running on port 8080'      │ │ return 'running on port 9090'      │
╰────────────────────────────────────╯ ╰────────────────────────────────────╯

╭─── Proposed Resolution ──────────────────────────────────────────────╮
│ Reconciliation: Use environment variable with fallback               │
│                                                                      │
│ return f'running on port {os.getenv("PORT", 9090)}'                  │
╰──────────────────────────────────────────────────────────────────────╯

[A]pply resolution | [E]dit resolution | [S]kip | [Ab]ort (default: Apply): a
✔ Applied resolution to conflict 1/1!
✔ All conflicts in 'src/app.py' successfully resolved!
Stage 'src/app.py' with 'git add'? [Y/n]: y
✔ Staged 'src/app.py'
```

### 10. System & Environment Info
Inspect detected OS, architecture, active shell, working directory, and git context:
```bash
shx info
```

---

## Running Tests

Run the full pytest suite and linter:

```bash
source .venv/bin/activate
ruff check .
pytest -v
```

---

## License

This project is licensed under the Apache 2.0 License. See the [LICENSE](LICENSE) file for details.
