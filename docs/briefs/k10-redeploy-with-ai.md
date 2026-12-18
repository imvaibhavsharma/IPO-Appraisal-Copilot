# K10: redeploy the AWS demo with everything since the first deployment, and turn the AI on

**For:** Kushagra · **From:** Vaibhav · **Due:** 19 Dec 2026, before the feature freeze · **About 1 hour 15 minutes**
(most of it waiting for the build and the demo load)

The site still runs the code of the first deployment. This brings it up to `main` and switches the AI on. Do every
step in order: step 6 (reload the demo) is new and matters, because a code update alone leaves the old Tonbo files on
the site.

## What changes on the site

1. **Outputs in the DCM desk's own layout.** The IPO Working opens with the desk's two sheets ("IPO working", "IPO
   Summary"), and the IC Note follows the desk's note (memo, executive summary, limits, current exposure, proposal,
   investment policy, regulatory limits, sign-off, Annexure 1 and 2). Strengths and strategies are the RHP's own
   headings, cited.
2. **Excel opens the workbooks without the "We found a problem with some content" prompt** (IPO Working, Exception
   Report, Audit Trail).
3. **Clean PDFs.** The image now installs the Carlito, Caladea and Liberation fonts, so the IC Note PDF looks like the
   Word file instead of falling back to a serif font, and table rows no longer split across pages.
4. **A precise label.** "Simulated data" now says that only the bank's figures (exposure, limits, policy values) are
   simulated and that the IPO figures are from the RHP.
5. **Audit Trail:** a plain-words "what happened" column and one line per event.
6. **Earlier changes:** the case list, New case, Archive, the new website look, the second-RHP readers and the
   "Prototype scope" note.
7. **AI on:** for a new case with Public documents, Groq writes the two AI sections (Competitive strengths, Key risks)
   and cross-checks table images. The Tonbo demo keeps its recorded answers.

After this the demo's fingerprint is `0e97fc4bd82b0a34` (it was `4931351903f2fd45` at the first deployment).

## Rules

- **The Groq key never goes in the repo, a chat group or a screenshot.** It goes only in `infra/aws/.env` on the
  server. That file is gitignored, and only root can read it.
- **Vaibhav makes a key only for this server** (Groq console > API Keys > Create, name it `aws-demo`) and sends it to
  you privately. Then it can be deleted after the hackathon without breaking anyone's laptop. The Groq account must
  be on the free plan: the worst case is then a rate limit (the AI sections come out empty), never a bill.
- **Groq sees Public documents only.** `llm/router.py` enforces this. Do not change it.
- **Never press Run on the Tonbo case.** A re-run would call Groq live instead of the recorded answers, and its AI
  sections could differ from the frozen demo.
- **Step 6 deletes the site's database** (the demo case and anything clicked on the site). That is intended: it is
  rebuilt from the Tonbo files in step 6. Do not run it once judges have the link.
- **Do not deploy while a judge may be using the site:** the API restarts, and any run in progress is lost.

## Steps

### 1. On your laptop: get the code and make the package

```powershell
git checkout main
git pull
git log --oneline -1      # must be fd9d5e4 or later
git status                # must be clean
```

`package.ps1` also packs files git does not ignore, committed or not. If `git status` lists anything
(for example `docs/project-overview.pdf`), move it out of the repo folder first.

```powershell
powershell -ExecutionPolicy Bypass -File infra\aws\package.ps1
```

This writes `Downloads\ipo-copilot.tar.gz`. It refuses to pack `.env`, `data/private` or `data/raw`.

### 2. AWS console: upload it

Upload `ipo-copilot.tar.gz` to the bucket's `deploy/` folder, replacing the old one.

### 3. On the server: unpack the new code

EC2 > the server > **Connect** > **Session Manager** > **Connect**, then:

```bash
sudo -i
BUCKET=ipo-copilot-demo-7421             # <-- your bucket
aws s3 cp s3://$BUCKET/deploy/ipo-copilot.tar.gz /tmp/
tar -xzf /tmp/ipo-copilot.tar.gz -C /opt/ipo-copilot
cd /opt/ipo-copilot/infra/aws
grep -n 'LLM_PROVIDER' docker-compose.yml               # must show: LLM_PROVIDER: ${LLM_PROVIDER:-mock}
grep -n 'carlito' ../../backend/Dockerfile               # must show the fonts line
```

### 4. On the server: add the AI settings to `.env`

The key is read without echoing, so it lands neither on screen nor in the shell history:

```bash
cd /opt/ipo-copilot/infra/aws
read -rsp 'Groq key: ' GROQ_KEY; echo       # paste the key, press Enter (nothing is shown)
sed -i -E '/^(LLM_PROVIDER|GROQ_API_KEY|LLM_TEXT_MODEL|LLM_VISION_MODEL)=/d' .env
printf 'LLM_PROVIDER=groq\nGROQ_API_KEY=%s\nLLM_TEXT_MODEL=openai/gpt-oss-120b\nLLM_VISION_MODEL=qwen/qwen3.8-27b\n' "$GROQ_KEY" >> .env
unset GROQ_KEY
chmod 600 .env
grep -c '^GROQ_API_KEY=.\+' .env            # must print 1 (the value itself is not printed)
```

### 5. On the server: rebuild and start

`setup.sh` keeps the site password and `.env`, including the HTTPS settings from `https.sh`. The image is rebuilt,
so it gets the new fonts:

```bash
cd /opt/ipo-copilot
bash infra/aws/setup.sh $BUCKET
```

The first build after new code takes 5 to 10 minutes.

### 6. On the server: reload the demo case (new)

The demo loader skips a case that already exists, so the old Tonbo case would keep its old files. Empty the database
only (the files in S3, the site password and the HTTPS certificate stay), then load the demo again. The API sets up
the empty database itself when it starts:

```bash
cd /opt/ipo-copilot/infra/aws
docker compose stop api db
docker compose rm -f db
docker volume rm ipo-copilot_pgdata
docker compose up -d --wait
nohup bash seed.sh > /root/seed.log 2>&1 &
tail -f /root/seed.log                   # Ctrl+C stops watching, not the load
```

It takes about 10 minutes and must end with `fingerprint 0e97fc4bd82b0a34 (as expected)`. The load always uses the
recorded answers, whatever `.env` says, so the Tonbo demo is the same as on the laptop. If it prints a different
fingerprint, stop and tell Vaibhav before anyone sees the site.

If `docker volume rm` says the volume is in use: `docker compose down` (no `-v`), then the `volume rm` again, then
`docker compose up -d --wait`.

If the load stops at Extraction with `StorageError: pages/…/0000.json already holds different bytes; storage is
write-once` (seen on 18 Dec): the page-words cache in S3 was written by an older image, and its key has no version.
Delete the `pages/` folder in the S3 bucket from the AWS console (the server's role cannot delete), then empty the
database again (the four lines above) and rerun `seed.sh`. The fingerprint must still match.

### 7. Check it

On the server:

```bash
curl -s -u cipher:THE-SITE-PASSWORD http://localhost:8080/health ; echo    # with HTTPS (https.sh)
# or, without https.sh:  curl -s -u cipher:THE-SITE-PASSWORD http://localhost/health
```

It must print `"llm_provider":"groq"`.

Then in a **private browser window**, on https://13-201-238-73.sslip.io/:

1. **Tonbo:** sign in as Demo Reviewer and open Tonbo. Click a value: the RHP page must open beside it.
2. **IC Note screen:** the sections start with Memo header, Executive summary, Promoter background.
3. **Outputs:** download and open each file:
   - **IPO Working:** opens in Excel with **no repair prompt**; the first two sheets are "IPO working" and
     "IPO Summary".
   - **IC Note PDF:** clean sans-serif text, ₹ signs shown, and under DRAFT a small red line starting
     "Simulated data: the bank's figures …".
   - **Audit Trail:** no repair prompt; column A is "what happened", one line per event.
4. **AI:** sign in as Demo Analyst > **New case**, check that the blue "Prototype scope" note is shown, and press
   **Cancel**. To see the AI write, do one test run on the site **before** the link goes to the judges:
   - create a case for a recent public IPO, upload its RHP marked **Public**, and press **Run**
     (10 to 15 minutes);
   - when it finishes, the IC Note's Key risks (and, where the RHP's strengths section was found, Competitive
     strengths) has sentences tagged [AI narrative], and the audit trail shows "AI model asked to draft …
     (groq: …)";
   - then sign in as Demo Reviewer and **Archive** that test case (reason: "AI test before judging"), so the
     judges' case list shows only Tonbo.

If `/health` still says `mock`: run `docker compose config | grep LLM_PROVIDER` in `infra/aws`. It must say `groq`;
if not, the `.env` lines are missing or misspelt. If a run fails or the AI sections stay empty:
`docker compose logs --tail 100 api` (a Groq rate limit shows as 429: wait a minute and re-run).

### 8. Tell Vaibhav

The time of the deploy, the fingerprint line from `/root/seed.log`, the `/health` output, and which checks passed.
Never send the key or the site password.

## Turning the AI off again

In `infra/aws` on the server: delete the four lines added in step 4 from `.env`, then run `docker compose up -d`.
`/health` then says `mock` again.

## After the hackathon

Delete the `aws-demo` key in the Groq console. Then delete the AWS resources as in README "Delete everything after
the hackathon".
