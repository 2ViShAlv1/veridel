#!/usr/bin/env bash
# Secret scan over the working tree AND the full git history. Exits 1 on any finding.
# Patterns: Anthropic/OpenAI/AWS/GitHub keys, private keys, and .env files that should never be committed.
set -u
cd "$(dirname "$0")/.."
PAT='sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[baprs]-[A-Za-z0-9-]{10,}'
fail=0
echo "== tracked files"
if git ls-files -z | xargs -0 grep -nIE "$PAT" -- 2>/dev/null; then fail=1; fi
echo "== git history"
if git log -p --all | grep -nE "$PAT"; then fail=1; fi
echo "== forbidden files in history"
if git log --all --name-only --pretty=format: | grep -E '(^|/)\.env$|credentials\.json|\.pem$|settings\.local\.json' | sort -u | grep .; then fail=1; fi
echo "== real-looking emails outside reserved example domains (tracked files)"
git ls-files -z | xargs -0 grep -nIoE '[A-Za-z0-9._%+-]+@(gmail|yahoo|hotmail|outlook|rediffmail)\.(com|in)' -- 2>/dev/null | head || true
[ $fail -eq 0 ] && echo "secret scan: CLEAN" || echo "secret scan: FINDINGS ABOVE"
exit $fail
