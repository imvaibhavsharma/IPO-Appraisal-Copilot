# K10: redeploy the AWS demo with the new code, and turn the AI on

**For:** Kushagra · **From:** Vaibhav · **Due:** 19 Dec 2026, before the feature freeze · **About 45 minutes**

## What changes on the site

1. **New code from `main`:**
   - A second company's RHP now reads more: cover name and CIN, offer details, promoters, registered office, and the
     strengths section. Results are in evaluation-report.md §5.1.
   - New case and an empty Overview show a "Prototype scope" note.
   - The Tonbo demo results are unchanged (fingerprint `0e97fc4bd82b0a34` since 18 Dec: the desk-layout outputs).
2. **AI on:** when someone creates a new case and uploads a public RHP, Groq writes the two AI sections (Competitive
   strengths, Key risks) and cross-checks table images. Today the site replays recorded answers, so a new company gets
   no AI sections.

`infra/aws/docker-compose.yml` now reads the AI settings from the server's `infra/aws/.env`, with `mock` as the
default. Without the new lines in `.env`, the site behaves exactly as it does now.

## Rules

- **The Groq key never goes in the repo, a chat group or a screenshot.** It goes only in `infra/aws/.env` on the
  server. That file is gitignored, and only root can read it.
- **Ask Vaibhav for a new key made only for this server** (Groq console > API Keys > Create, name it `aws-demo`).
  Then it can be deleted after the hackathon without breaking anyone's laptop. Check that the Groq account is on
  the free plan: the worst case is then a rate limit (the AI sections come out empty), never a bill.
- **Groq sees Public documents only.** `llm/router.py` enforces this. Do not change it.
- **Do not press Run on the Tonbo case afterwards.** A re-run would call Groq live instead of the recorded answers,
  and its AI sections could differ from the frozen demo. Its current results stay as they are.
- **Do not deploy while a judge may be using the site:** the API restarts, and any run in progress is lost.

## Steps

### 1. On your laptop: get the code and make the package

```powershell
git checkout main
git pull
git status            # must be clean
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
grep -n 'LLM_PROVIDER' docker-compose.yml     # must show: LLM_PROVIDER: ${LLM_PROVIDER:-mock}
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

`setup.sh` keeps the database, the site password and `.env`, including the HTTPS settings from `https.sh`:

```bash
cd /opt/ipo-copilot
bash infra/aws/setup.sh $BUCKET
```

The first build after new code takes a few minutes.

### 6. Check it

On the server:

```bash
curl -s -u cipher:THE-SITE-PASSWORD http://localhost:8080/health ; echo    # with HTTPS (https.sh)
# or, without https.sh:  curl -s -u cipher:THE-SITE-PASSWORD http://localhost/health
```

It must print `"llm_provider":"groq"`.

Then in a **private browser window**, on https://13-201-238-73.sslip.io/:

1. **Tonbo:** sign in as Demo Reviewer, open Tonbo, and check that the Overview and the IC Note look as before.
   Click a value: the RHP page must open (PDF viewer).
2. **New case:** sign in as Demo Analyst > **New case**. The blue "Prototype scope" note must be above the form.
   Press **Cancel**; do not create a test case on the judges' site. If you want to try a full run, do it on a
   laptop instead, or archive the test case afterwards.

If `/health` still says `mock`: run `docker compose config | grep LLM_PROVIDER` in `infra/aws`. It must say `groq`;
if not, the `.env` lines are missing or misspelt. If runs fail: `docker compose logs --tail 100 api`.

### 7. Tell Vaibhav

The time of the deploy, the `/health` output, and that both checks passed. Never send the key or the site password.

## Turning the AI off again

In `infra/aws` on the server: delete the four lines added in step 4 from `.env`, then run `docker compose up -d`.
`/health` then says `mock` again.

## After the hackathon

Delete the `aws-demo` key in the Groq console. Then delete the AWS resources as in README "Delete everything after
the hackathon".
