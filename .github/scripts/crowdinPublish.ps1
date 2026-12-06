$ErrorActionPreference = 'Stop'

# The base branch (e.g. main) requires PRs + passing status checks, so new
# commits are pushed to a dedicated branch and opened/updated as a PR
# instead of being pushed directly.

$baseBranch = git symbolic-ref --short HEAD
# Compare with origin: HEAD already holds this run's translation commit.
$baseCommit = git rev-parse "origin/$baseBranch"
if ($LASTEXITCODE -ne 0) {
    throw "git rev-parse origin/$baseBranch failed with exit code $LASTEXITCODE"
}

$repository = $env:GITHUB_REPOSITORY
$headCommit = git rev-parse HEAD

if ($headCommit -eq $baseCommit) {

    Write-Host "DEBUG: No new commits to publish."
}
elseif ([string]::IsNullOrWhiteSpace($env:APP_TOKEN)) {

    Write-Host "WARNING: APP_TOKEN is not set; skipping publish. New commits exist only in this run's checkout."
}
else {

    $env:GH_TOKEN = $env:APP_TOKEN
    $l10nBranch = "l10n/crowdin-sync"

    # Keep this out of the sync step: l10nUtil.exe rejects an origin URL carrying userinfo.
    git remote set-url origin "https://x-access-token:$($env:APP_TOKEN)@github.com/$repository.git"

    git branch -f $l10nBranch HEAD
    git push --force origin "${l10nBranch}:${l10nBranch}"
    if ($LASTEXITCODE -ne 0) {
        throw "git push to $l10nBranch failed with exit code $LASTEXITCODE"
    }

    $existingPr = gh pr list --repo $repository --base $baseBranch --head $l10nBranch --state open --json number --jq ".[0].number"
    if ($LASTEXITCODE -ne 0) {
        throw "gh pr list failed with exit code $LASTEXITCODE"
    }

    if ([string]::IsNullOrWhiteSpace($existingPr)) {

        gh pr create --repo $repository --base $baseBranch --head $l10nBranch `
            --title "l10n: sync translations from Crowdin" `
            --body "Automated translation sync from Crowdin. Review before merging."
        if ($LASTEXITCODE -ne 0) {
            throw "gh pr create failed with exit code $LASTEXITCODE"
        }

        Write-Host "SUCCESS: Opened a new translation sync PR."
    }
    else {

        Write-Host "SUCCESS: Updated existing translation sync PR #$existingPr."
    }
}
