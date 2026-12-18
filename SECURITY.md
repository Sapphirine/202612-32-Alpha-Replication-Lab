# Security policy

## Supported boundary

This is a local, single-user research application, not a production internet service. It has no multi-user authentication or tenant isolation. Keep its listener on localhost. Do not expose it publicly with arbitrary PDF uploads or shared provider credentials.

## Credentials and incident response

Use local environment variables or an untracked `.env`. Never place real credentials in `.env.example`, source, reports, issues, screenshots or pull requests. The supplied working archive contained populated provider credentials; this public distribution excludes them. Rotate the affected credentials before reuse. Removing a file or adding a `.gitignore` rule does not revoke a credential or erase existing Git history.

The publisher should revoke/rotate compromised credentials before handling history cleanup. Follow [GitHub's sensitive-data guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository) for an already published secret. Do not run destructive history-rewriting commands without reviewing their effects on collaborators.

## Research data and model inputs

Uploaded papers, parsed pages, model receipts, factor files and raw QC responses are private runtime artifacts. Use materials you may transmit and store. The sample in this repository contains only a reviewed subset of saved portfolio-level output, not raw market data. Sanitization is not a legal or licensing determination.

PDF text is untrusted data. Models cannot invoke tools or execute code, and evidence is checked before the fixed strategy runs. These safeguards do not prove semantic correctness or make the bounded PDF parser a hardened sandbox.

## Reporting a vulnerability

Do not post keys, raw provider responses or private PDFs in a public issue. Use GitHub's private vulnerability reporting when the owner enables it; otherwise arrange a private channel with the owner first. No security contact address has been invented for this repository.

## Publication checker

`scripts/check_public_repo.py` scans publication candidates or staged blobs for disallowed paths, common credential patterns and personal-machine paths. It does not scan remote Git history, discover every secret, certify ownership, or establish provider permissions. Always review `git diff --cached` and the intended repository visibility.
