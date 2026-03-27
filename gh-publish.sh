#!/usr/bin/env bash
# gh-publish.sh — One-command GitHub publisher for local projects
# Usage: gh-publish.sh <project-dir> [--private] [--description "..."]
#
# What it does:
#   1. Adds a language-appropriate .gitignore if missing
#   2. Initializes git if needed
#   3. Creates the GitHub repo (public by default)
#   4. Commits and pushes everything
#
# Requirements: gh CLI authenticated, git configured

set -euo pipefail

# --- Args ---
PROJECT_DIR="${1:?Usage: gh-publish.sh <project-dir> [--private] [--description \"...\"]}"
PROJECT_DIR="$(cd "$PROJECT_DIR" && pwd)"  # resolve to absolute
PROJECT_NAME="$(basename "$PROJECT_DIR")"
VISIBILITY="public"
DESCRIPTION=""

shift
while [[ $# -gt 0 ]]; do
  case "$1" in
    --private) VISIBILITY="private"; shift ;;
    --description) DESCRIPTION="$2"; shift 2 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

GH_USER="$(gh api user -q .login)"
REPO_SLUG="$GH_USER/$PROJECT_NAME"

echo "==> Publishing: $PROJECT_NAME"
echo "    Path:       $PROJECT_DIR"
echo "    Visibility: $VISIBILITY"
echo "    Repo:       https://github.com/$REPO_SLUG"
echo ""

# --- .gitignore ---
if [[ ! -f "$PROJECT_DIR/.gitignore" ]]; then
  echo "==> Adding .gitignore"
  GITIGNORE=""

  # Detect project type and build appropriate .gitignore
  if [[ -f "$PROJECT_DIR/package.json" ]]; then
    GITIGNORE+="node_modules/
dist/
.env
.env.*
*.log
.DS_Store
"
  fi

  if ls "$PROJECT_DIR"/*.py &>/dev/null || [[ -d "$PROJECT_DIR/notebooks" ]]; then
    GITIGNORE+="__pycache__/
*.pyc
.venv/
venv/
.env
.ipynb_checkpoints/
*.egg-info/
.DS_Store
"
  fi

  if [[ -f "$PROJECT_DIR/Cargo.toml" ]]; then
    GITIGNORE+="target/
.DS_Store
"
  fi

  # Fallback: always ignore these
  if [[ -z "$GITIGNORE" ]]; then
    GITIGNORE=".DS_Store
.env
.env.*
*.log
"
  fi

  echo "$GITIGNORE" > "$PROJECT_DIR/.gitignore"
fi

# --- Git init ---
if [[ ! -d "$PROJECT_DIR/.git" ]]; then
  echo "==> Initializing git repo"
  git -C "$PROJECT_DIR" init -b main
fi

# --- Check if remote already exists ---
if git -C "$PROJECT_DIR" remote get-url origin &>/dev/null; then
  echo "==> Remote 'origin' already set: $(git -C "$PROJECT_DIR" remote get-url origin)"
else
  # --- Create GitHub repo ---
  echo "==> Creating GitHub repo ($VISIBILITY)"
  if [[ -n "$DESCRIPTION" ]]; then
    gh repo create "$REPO_SLUG" --"$VISIBILITY" --description "$DESCRIPTION" --source "$PROJECT_DIR" --remote origin
  else
    gh repo create "$REPO_SLUG" --"$VISIBILITY" --source "$PROJECT_DIR" --remote origin
  fi
fi

# --- Stage, commit, push ---
cd "$PROJECT_DIR"
git add -A

if git diff --cached --quiet 2>/dev/null; then
  echo "==> No new changes to commit"
else
  echo "==> Committing..."
  git commit -m "Initial commit — published via gh-publish"
fi

# Push (set upstream if needed)
BRANCH="$(git branch --show-current)"
echo "==> Pushing to origin/$BRANCH"
git push -u origin "$BRANCH"

echo ""
echo "✅ Published: https://github.com/$REPO_SLUG"
