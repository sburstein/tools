#!/usr/bin/env bash
# gh-sync.sh — Auto-discover, publish, and push local projects to GitHub
#
# Runs on a schedule. Scans ~/. For each project directory:
#   - SKIP if on the blocklist (personal, notes, system dirs)
#   - SKIP if it fails security checks (secrets, credentials, PII)
#   - PUBLISH if it's a project without a GitHub remote
#   - PUSH if it has unpushed commits
#
# Usage: gh-sync.sh [--dry-run]

set -euo pipefail

SCAN_DIR="$HOME"
PUBLISH_SCRIPT="$HOME/tools/gh-publish.sh"
LOG_FILE="$HOME/tools/.gh-sync.log"
DRY_RUN=false

[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=true

log() { echo "[$(date '+%Y-%m-%d %H:%M')] $*" | tee -a "$LOG_FILE"; }

# ============================================================
# BLOCKLIST — directories that should NEVER be published
# ============================================================
BLOCKED_DIRS=(
  # System / macOS
  "Applications"
  "Calibre Library"
  "Desktop"
  "Documents"
  "Downloads"
  "Library"
  "Movies"
  "Music"
  "Pictures"
  "Public"
  # Personal notes & plans — not for public consumption
  "docs"
  "agent-knowledge"
  # Home / smart-home automation — exposes LAN topology, device IDs, presence/behavior logs
  "home-agent"
  "home-hub"
  "macbook-hub-dashboard"
  "projects"
  # Claude Code internals
  ".claude"
  # Third-party clones (not your code)
  "claude-resources"
  # Go module cache
  "go"
  # Hidden dirs
  ".nvm"
  ".npm"
  ".config"
  ".local"
  ".cache"
  ".Trash"
)

is_blocked() {
  local name="$1"
  for blocked in "${BLOCKED_DIRS[@]}"; do
    [[ "$name" == "$blocked" ]] && return 0
  done
  # Block anything starting with . (hidden dirs)
  [[ "$name" == .* ]] && return 0
  return 1
}

# ============================================================
# SECURITY CHECKS — scan for secrets before any publish/push
# ============================================================
DANGEROUS_PATTERNS=(
  '(?i)password\s*[:=]\s*["\x27].+'          # password = "..."
  '(?i)api[_-]?key\s*[:=]\s*["\x27].+'       # api_key = "..."
  '(?i)secret[_-]?key\s*[:=]\s*["\x27].+'    # secret_key = "..."
  '(?i)access[_-]?token\s*[:=]\s*["\x27].+'  # access_token = "..."
  'AKIA[0-9A-Z]{16}'                          # AWS access key
  '-----BEGIN (RSA |EC |DSA )?PRIVATE KEY'    # Private keys
  '(?i)bearer\s+[a-z0-9_\-\.]{20,}'          # Bearer tokens
  'ghp_[a-zA-Z0-9]{36}'                       # GitHub PAT
  'sk-[a-zA-Z0-9]{32,}'                       # OpenAI/Anthropic keys
  'xox[bpras]-[a-zA-Z0-9\-]+'                 # Slack tokens
  # Home / network recon — hardcoded private LAN device tables
  '["\x27]ip["\x27]\s*:\s*["\x27](192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.)'  # device table w/ private IP
  '(192\.168\.[0-9]{1,3}\.[0-9]{1,3}).{0,40}(192\.168\.[0-9]{1,3}\.[0-9]{1,3})'   # 2+ private IPs in one file
)

DANGEROUS_FILES=(
  ".env"
  ".env.local"
  ".env.production"
  "*.pem"
  "*.key"
  "*.p12"
  "*.pfx"
  "credentials.json"
  "secrets.json"
  "secrets.yaml"
  "secrets.yml"
  "id_rsa"
  "id_ed25519"
  "*.keystore"
  "token.json"
  "service-account*.json"
  # Home automation / personal-activity artifacts
  "*_config.json"          # tuya_config.json, hue_config.json, etc.
  "actions.jsonl"          # smart-home / agent activity log (presence + behavior)
  "*.plist"                # launchd agents — embed home paths + service labels
)

security_check() {
  local dir="$1"
  local issues=()

  # Check for dangerous files
  for pattern in "${DANGEROUS_FILES[@]}"; do
    found=$(find "$dir" -maxdepth 4 -name "$pattern" -not -path "*/node_modules/*" -not -path "*/.git/*" -not -path "*/.venv/*" 2>/dev/null || true)
    if [[ -n "$found" ]]; then
      issues+=("BLOCKED FILE: $found")
    fi
  done

  # Check for secrets in file contents (skip binaries/node_modules)
  for pattern in "${DANGEROUS_PATTERNS[@]}"; do
    hits=$(grep -rPl "$pattern" "$dir" \
      --include="*.py" --include="*.js" --include="*.ts" --include="*.json" \
      --include="*.yaml" --include="*.yml" --include="*.toml" --include="*.cfg" \
      --include="*.conf" --include="*.env*" --include="*.sh" --include="*.html" \
      2>/dev/null | grep -v node_modules | grep -v .git | head -3 || true)
    if [[ -n "$hits" ]]; then
      issues+=("SECRET PATTERN ($pattern) in: $hits")
    fi
  done

  # Check for large files that shouldn't be in git (>10MB)
  large=$(find "$dir" -maxdepth 4 -type f -size +10M \
    -not -path "*/node_modules/*" -not -path "*/.git/*" \
    -not -path "*/.venv/*" -not -path "*/.parcel-cache/*" \
    -not -name "*.lock" -not -name "pnpm-lock.yaml" \
    2>/dev/null | head -3 || true)
  if [[ -n "$large" ]]; then
    issues+=("LARGE FILE (>10MB): $large")
  fi

  if [[ ${#issues[@]} -gt 0 ]]; then
    for issue in "${issues[@]}"; do
      log "  ⚠️  $issue"
    done
    return 1
  fi
  return 0
}

# ============================================================
# DETECT if a directory is a real project (not just random files)
# ============================================================
is_project() {
  local dir="$1"
  # Has code files or project markers
  [[ -f "$dir/package.json" ]] && return 0
  [[ -f "$dir/Cargo.toml" ]] && return 0
  [[ -f "$dir/setup.py" ]] && return 0
  [[ -f "$dir/pyproject.toml" ]] && return 0
  [[ -f "$dir/Makefile" ]] && return 0
  [[ -f "$dir/README.md" ]] && return 0
  [[ -f "$dir/index.html" ]] && return 0
  # Has multiple code files
  local code_count
  code_count=$(find "$dir" -maxdepth 2 \( -name "*.py" -o -name "*.js" -o -name "*.ts" -o -name "*.tsx" -o -name "*.go" -o -name "*.rs" -o -name "*.html" -o -name "*.css" \) -not -path "*/node_modules/*" 2>/dev/null | wc -l)
  [[ "$code_count" -ge 2 ]] && return 0
  return 1
}

# ============================================================
# MAIN LOOP
# ============================================================
log "=== gh-sync started (dry_run=$DRY_RUN) ==="

PUBLISHED=0
PUSHED=0
SKIPPED=0
BLOCKED_SEC=0

for dir in "$SCAN_DIR"/*/; do
  [[ ! -d "$dir" ]] && continue
  name="$(basename "$dir")"

  # Skip blocked directories
  if is_blocked "$name"; then
    continue
  fi

  # Skip non-projects
  if ! is_project "$dir"; then
    log "SKIP (not a project): $name"
    ((SKIPPED++))
    continue
  fi

  # Security check
  if ! security_check "$dir"; then
    log "🛑 BLOCKED (security): $name — fix issues above before publishing"
    ((BLOCKED_SEC++))
    continue
  fi

  # Check git state
  if [[ -d "$dir/.git" ]]; then
    # Already a git repo — check if remote exists and push if needed
    remote=$(git -C "$dir" remote get-url origin 2>/dev/null || echo "")
    if [[ -z "$remote" ]]; then
      # Git repo but no remote — publish it
      log "📤 PUBLISH (git, no remote): $name"
      if [[ "$DRY_RUN" == false ]]; then
        "$PUBLISH_SCRIPT" "$dir" || log "  ❌ Failed to publish $name"
        ((PUBLISHED++))
      fi
    else
      # Has remote — check for unpushed commits
      branch=$(git -C "$dir" branch --show-current 2>/dev/null || echo "main")
      git -C "$dir" fetch origin "$branch" --quiet 2>/dev/null || true
      unpushed=$(git -C "$dir" log "origin/$branch..$branch" --oneline 2>/dev/null || echo "")
      if [[ -n "$unpushed" ]]; then
        log "📤 PUSH (unpushed commits): $name"
        if [[ "$DRY_RUN" == false ]]; then
          git -C "$dir" push origin "$branch" 2>&1 | tee -a "$LOG_FILE" || log "  ❌ Push failed for $name"
          ((PUSHED++))
        fi
      fi

      # Check for uncommitted changes
      if [[ -n "$(git -C "$dir" status --porcelain 2>/dev/null)" ]]; then
        log "📝 UNCOMMITTED CHANGES: $name — auto-committing"
        if [[ "$DRY_RUN" == false ]]; then
          git -C "$dir" add -A
          git -C "$dir" commit -m "Auto-sync update $(date '+%Y-%m-%d')" 2>&1 | tee -a "$LOG_FILE"
          git -C "$dir" push origin "$branch" 2>&1 | tee -a "$LOG_FILE" || log "  ❌ Push failed for $name"
          ((PUSHED++))
        fi
      fi
    fi
  else
    # No git at all — new project, publish it
    log "📤 PUBLISH (new): $name"
    if [[ "$DRY_RUN" == false ]]; then
      "$PUBLISH_SCRIPT" "$dir" || log "  ❌ Failed to publish $name"
      ((PUBLISHED++))
    fi
  fi
done

log "=== gh-sync complete: published=$PUBLISHED pushed=$PUSHED skipped=$SKIPPED blocked=$BLOCKED_SEC ==="
