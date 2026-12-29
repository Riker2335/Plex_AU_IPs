# Plex allow list for the UniFi port forward

Builds `plex-allow.txt`, a plain list of IPv4 CIDRs (one per line) that UniFi
reads as a **Dynamic** list on the "Carbonek - Plex" port forward.

The list is the union of:

1. **Australian IPv4 ranges** from APNIC's delegation file (authoritative, updated daily).
2. **Plex's "worker" IPs**, the servers that run the Remote Access reachability check
   (`sidekiqIPs.txt`, linked from Plex's "Troubleshooting Remote Access" article).
3. **Your own additions** in `extra-cidrs.txt` (optional).

A GitHub Action rebuilds it daily. Only public address ranges are published, so a
public repo is fine.

## One-time setup

1. Create a new **public** GitHub repository, for example `plex-allowlist`.
2. Add these files, keeping the folder layout:
   - `build_list.py`
   - `extra-cidrs.txt`
   - `README.md`
   - `.github/workflows/update.yml`

   The web uploader often skips the hidden `.github` folder. If it does, use
   **Add file > Create new file**, type `.github/workflows/update.yml` as the name
   and paste the contents in.
3. **Settings > Actions > General > Workflow permissions**: choose
   **Read and write permissions**, then Save.
4. **Actions** tab > **Update allow list** > **Run workflow**.
5. When it finishes (about a minute), `plex-allow.txt`, `plex-ips.txt` and
   `status.json` appear in the repo. Open `status.json` and check `entries`
   (it must be under 10,000) and `warnings`.
6. Your list URL is:

   `https://raw.githubusercontent.com/<your-github-name>/plex-allowlist/main/plex-allow.txt`

   Open it in a browser first. You should see one CIDR per line.

## UniFi

Port forward "Carbonek - Plex" > **From: Limited > List > New List**:

- Source: **Dynamic**
- URL: the raw URL above
- Update Interval: **24 Hours**

Keep the forward on **Any** until the list URL loads correctly in a browser.

## Safety checks

The script refuses to write a list (the run fails and the last good list stays
online) if:

- there are more than 9,900 entries (UniFi's limit is reported as 10,000)
- there are fewer than 1,500 entries
- the total address count is outside 30 to 120 million (Australia is roughly 50 million)
- any single block is larger than a /8
- the APNIC download fails or has no AU rows

Private and reserved ranges are dropped automatically. If the Plex list cannot be
fetched, the last cached copy (`plex-ips.txt`) is used and a warning is recorded in
`status.json`. If a check trips because Australia legitimately grew, adjust the
constants near the top of `build_list.py`.

## If Remote Access turns red in Plex

Plex's published worker list is described as automatically updated, but some users
report it going stale. Look in the Plex server log for lines like
`reachability check` to see which IP is connecting, and add it to
`extra-cidrs.txt`.

## Keeping it running

- GitHub emails you when a scheduled run fails.
- `status.json` changes each day, so the repo always has recent activity. GitHub
  switches off scheduled workflows in repos with no activity for 60 days.
- The workflow uses `actions/checkout@v4` and `actions/setup-python@v5`. Bump them
  to the latest major versions if GitHub warns that they are deprecated.
