#!/usr/bin/env bats
load test_helper

# Execute the fenced Bash from the prompts against disposable Git repos.
phase() {
  awk -v heading="$2" 'index($0, heading ":") == 1 { found=1 }
    found && /^[ ]*```bash$/ { code=1; next }
    code && /^[ ]*```$/ { exit }
    code { print }' "$REPO_ROOT/prompts/$1.md"
}

setup() {
  setup_package_test
  export TMPDIR="$TEST_ROOT/tmp" OWNER=upstream REPO=widget PR_NUMBER=7
  mkdir -p "$TMPDIR"
  cd "$TEST_ROOT"
  git init -q source
  cd source
  git config user.name Test
  git config user.email test@example.com
  printf 'base\n' >tracked
  git add tracked
  git commit -qm base
  export EXPECTED_HEAD=$(git rev-parse HEAD)
}

@test "overlapping review runs allocate distinct directories and leave earlier files alone" {
  local allocate checkout first RUN_DIR WT REVIEW_HEAD
  local REPO_URL="$TEST_ROOT/upstream.git"
  git init --bare -q "$REPO_URL"
  git push -q "$REPO_URL" "HEAD:refs/pull/$PR_NUMBER/head"
  allocate=$(phase review-prs '### 5a')
  checkout=$(phase review-prs '### 5b')
  eval "$allocate"; eval "$checkout"
  first=$WT
  printf 'keep\n' >"$first/sentinel"
  eval "$allocate" >"$TEST_ROOT/reported"; eval "$checkout"
  grep -F "Leaving existing directory: ${first%/*}" "$TEST_ROOT/reported"
  [ "$WT" != "$first" ]
  eval "$(phase review-prs '### 7c')"
  rmdir "$RUN_DIR"
  [ "$(<"$first/sentinel")" = keep ]
}

@test "polish leaves staged and untracked files in both clones through zero and one fix" {
  local prefix="$TMPDIR/polish-pr-$OWNER-$REPO-$PR_NUMBER" WT count
  local allocate checkout gate cleanup BASE_REPO_URL="$TEST_ROOT/upstream.git"
  allocate=$(phase polish-pr '### 1a')
  checkout=$(phase polish-pr '### 1b')
  gate=$(phase polish-pr '## Phase 3')
  cleanup=$(phase polish-pr '## Phase 6')
  git init --bare -q "$BASE_REPO_URL"
  git push -q "$BASE_REPO_URL" HEAD:refs/heads/main "HEAD:refs/pull/$PR_NUMBER/head"
  git commit -qm 'not on PR' --allow-empty
  git clone -q -b main "$BASE_REPO_URL" ../other
  git remote add origin "$TEST_ROOT/other"
  git push -q origin "HEAD:refs/pull/$PR_NUMBER/head"
  git worktree add -q --detach "$prefix-kept" "$EXPECTED_HEAD"
  git -C ../other worktree add -q --detach "$prefix-other" "$EXPECTED_HEAD"
  for dir in "$prefix-kept" "$prefix-other"; do
    printf 'staged\n' >"$dir/staged"
    printf 'untracked\n' >"$dir/untracked"
    git -C "$dir" add staged
  done
  for count in 0 1; do
    eval "$allocate"
    eval "$checkout"
    START_HEAD=$EXPECTED_HEAD
    eval "$gate"
    if [ "$count" -eq 1 ]; then
      printf 'fix\n' >>"$WT/tracked"
      git -C "$WT" add -- tracked
      git -C "$WT" commit -qm polish
      [ "$(git -C "$WT" show --format= --name-only HEAD)" = tracked ]
    else
      [ "$(git -C "$WT" rev-parse HEAD)" = "$EXPECTED_HEAD" ]
      eval "$cleanup"
    fi
    for dir in "$prefix-kept" "$prefix-other"; do
      [ "$(git -C "$dir" status --porcelain)" = $'A  staged\n?? untracked' ]
      [ "$(git -C "$dir" show :staged)" = staged ]
      [ "$(<"$dir/untracked")" = untracked ]
      [ "$(git -C "$dir" rev-parse HEAD)" = "$EXPECTED_HEAD" ]
    done
  done
}

@test "push pins the PR repository, head repository and branch even at the same SHA" {
  export HEAD_REPO=fork/widget HEAD_REF=refs/heads/topic WT="$PWD"
  export HEAD_URL="$TEST_ROOT/target.git" PR_JSON="$TEST_ROOT/pr.json"
  git init --bare -q "$HEAD_URL"
  git push -q "$HEAD_URL" "HEAD:$HEAD_REF" HEAD:refs/heads/same-sha
  git commit -qm polish --allow-empty
  export FIX_COMMIT=$(git rev-parse HEAD)
  stub_command gh '[ "$*" = "api --hostname github.com repos/upstream/widget/pulls/7" ] && cat "$PR_JSON"'
  local push target moved
  push="$(phase polish-pr '### 0d')"$'\n'"$(phase polish-pr '### 4e')"
  target='{"number":7,"state":"open","base":{"repo":{"full_name":"upstream/widget"}},"head":{"repo":{"full_name":"fork/widget"},"ref":"topic","sha":"'"$EXPECTED_HEAD"'"}}'
  for mismatch in "${target/upstream\/widget/fork\/widget}" \
    "${target/fork\/widget/other\/widget}" "${target/\"topic\"/\"same-sha\"}"; do
    printf '%s\n' "$mismatch" >"$PR_JSON"
    run bash -c "$push"
    [ "$status" -ne 0 ]
    [ "$(git --git-dir="$HEAD_URL" rev-parse "$HEAD_REF")" = "$EXPECTED_HEAD" ]
    [ "$(git --git-dir="$HEAD_URL" rev-parse refs/heads/same-sha)" = "$EXPECTED_HEAD" ]
  done
  printf '%s\n' "$target" >"$PR_JSON"
  moved=$(git commit-tree HEAD^{tree} -p "$EXPECTED_HEAD" -m concurrent)
  git push -q "$HEAD_URL" "$moved:$HEAD_REF"
  run bash -c "$push"
  [ "$status" -ne 0 ]
  [ "$(git --git-dir="$HEAD_URL" rev-parse "$HEAD_REF")" = "$moved" ]
  git --git-dir="$HEAD_URL" update-ref "$HEAD_REF" "$EXPECTED_HEAD"
  # Drop the branch after ls-remote but before push. A normal push would recreate it.
  run bash -c 'git() {
    if [[ "$*" == *"push --no-follow-tags"* ]]; then
      command git --git-dir="$HEAD_URL" update-ref -d "$HEAD_REF"
    fi
    command git "$@"
  }
  '"$push"
  [ "$status" -ne 0 ]
  [[ "$output" == *"stale info"* ]]
  git --git-dir="$HEAD_URL" update-ref "$HEAD_REF" "$EXPECTED_HEAD"
  run bash -c "$push"
  [ "$status" -eq 0 ]
  [ "$(git --git-dir="$HEAD_URL" rev-parse "$HEAD_REF")" = "$FIX_COMMIT" ]
  [ "$(git --git-dir="$HEAD_URL" rev-parse refs/heads/same-sha)" = "$EXPECTED_HEAD" ]
}
