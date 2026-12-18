# Publish the clean repository to GitHub

## Start with this directory, not the working project

Extract `Alpha_Replication_Lab_GitHub_Ready_Latest.zip` and open its inner `alpha-replication-lab` folder. Keep the original working project and successful runtime as a private demo backup. This package contains no Git history, real `.env`, database, virtual environment, paper PDF or downloaded data.

Do not upload the original ZIP or copy those private directories back into the publication folder. Rotate credentials previously included in a shared archive. `.env.example` is a safe configuration template, not an account setup.

## Check first

In the clean repository root:

```bash
python3 scripts/check_public_repo.py --release
```

`--release` checks every packaged file, including normally ignored paths. After local setup, `.venv` and `.env` are expected local-only files: use normal or staged mode instead, and never force-add them.

## Create a fresh repository

```bash
git init -b main
git add --dry-run .
git add .
python3 scripts/check_public_repo.py --staged
git diff --cached --stat
git diff --cached --name-only
```

Review the changes. No private PDF, database, factor data, model receipt or credential should be staged. Then:

```bash
git commit -m "Prepare Alpha Replication Lab for publication"
```

If Git requests an identity, configure a real name and an email you intend to expose in commit metadata; the GitHub-provided no-reply address is another option. This package does not set an identity for you.

## Upload with GitHub CLI

Confirm `gh` is installed, then authenticate:

```bash
gh auth login
gh auth status
```

Create a private repository first:

```bash
gh repo create alpha-replication-lab   --private   --source=.   --remote=origin   --description "AI-assisted paper analysis and QuantConnect momentum-strategy testing"   --push

gh repo view --web
```

Use `--public` instead only after checking course requirements, ownership, licensing, and sample-output publication rights. The commands create a remote repository only when you execute them; none was created during package preparation.

If the remote already exists, do not recreate it or force-push. Use its exact clone URL with `git remote add origin ...` (or inspect the existing origin), then push to the intended branch. Avoid blindly combining unrelated histories.

## Verify on GitHub

Check that `README.md`, source directories, `.github/workflows/ci.yml`, `.gitignore` and `.env.example` are visible. Confirm real `.env`, runtime, PDFs, ZIPs and credentials are absent. Read the first Actions result; a workflow file is not proof a remote CI run succeeded. Record any installation or Python-platform issues instead of removing checks without investigation.

Choose a license deliberately before presenting the repository as open source. Do not add a success badge before CI has run.

## Future changes

```bash
git status --short
git add path/to/changed-file
python3 scripts/check_public_repo.py --staged
git diff --cached
git commit -m "Describe the verified change"
git push
```

## References

- [GitHub CLI: repository creation](https://cli.github.com/manual/gh_repo_create)
- [GitHub: removing sensitive data](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)
