# Deploy the demo on AWS, step by step

For someone who has never used AWS. Each step says **why** we use the service, **where else** it is used, and
**what to do**. Console screens change often, so a button may be worded slightly differently.

This is a small demo deployment on one server. The larger plan for a bank is in [aws-plan.md](../aws-plan.md);
section 12 below links the two.

## The picture

```
Browser --HTTPS--> CloudFront --HTTP--> EC2 server (Mumbai)
                                        |- gateway (nginx): shared password, screens, passes /api on
                                        |- api (FastAPI): pipeline, LibreOffice, Tesseract
                                        |- db (PostgreSQL)
                                                |
                                                +--IAM role--> S3 bucket: PDFs and generated files
```

| Service | Its job here | In everyday terms |
| --- | --- | --- |
| IAM | Who may do what | ID cards and door permissions |
| AWS Budgets | Email before money runs out | A spending alert on a card |
| S3 | Stores PDFs and output files | An unlimited file cupboard |
| EC2 | Runs our containers | A rented computer |
| Security group | Decides who can reach the server | The guard at the gate |
| Systems Manager | Opens a terminal on the server | A secure remote desktop, text only |
| Elastic IP | Keeps the server's address fixed | A permanent phone number |
| CloudFront | Gives an `https://` address | The public reception desk |

**Why one server?** A pipeline run is a background task inside the API process, and the list of jobs is in that
process's memory. The SQS worker and Cognito sign-in that a multi-server setup needs are not built yet
([roadmap](../../docs/roadmap.md)). One server runs the app exactly as it runs in Docker on a laptop.

## Cost

Estimates for Mumbai; check the AWS pricing pages before quoting them.

| Item | Running all the time | Server stopped |
| --- | --- | --- |
| EC2 `m7i-flex.large` (2 vCPU, 8 GB), about USD 0.10 an hour | ~73 a month | 0 |
| Disk, 30 GB | ~3 a month | ~3 a month |
| Public IPv4 address | ~4 a month | ~4 a month |
| S3 and CloudFront at demo volumes | under 1 | under 1 |
| **Total** | **~USD 80 a month (~2.7 a day)** | **~USD 7 a month** |

New accounts get USD 100 in credits, and up to USD 100 more for small learning tasks such as creating a budget.

## Rules

- **Never upload the bank's data package** (`usecase 2_IPO Working Note`, `data/private`). Only the public Tonbo
  PDFs and the simulated files go to AWS.
- Never put passwords, AWS keys or the account ID in this repo.
- Keep the laptop demo (`make demo`) working as the fallback.

---

## Step 0. Collect the files

Put these six files from the team's Drive in `data/raw/tonbo/`. The demo case does not load without all six:

`rhp.pdf`, `drhp.pdf`, `price_band_ad_en.pdf`, `price_band_ad_jansatta.pdf`, `anchor_letter.pdf`,
`anchor_letter_scanned.pdf`

`data/sources.yaml` marks some files "third-party site: keep in Drive only". Ask the team lead before putting those
in S3, even though the bucket is private and the site has a password.

Then pack the code. In PowerShell, from the repo root:

```powershell
powershell -ExecutionPolicy Bypass -File infra\aws\package.ps1
```

This makes `Downloads\ipo-copilot.tar.gz`. It leaves out everything git ignores, so secrets and PDFs stay out.

## Step 1. Create the account

**Choose the right sign-up.** AWS has two. The newer one places accounts from India in **Sydney** and you cannot
change that. Use **Sign up for AWS (advanced)**, which lets you choose Mumbai:
<https://signin.aws.amazon.com/signup?request_type=register>

1. Enter your email and an account name, then a strong password.
2. Choose the **Free** account plan. It cannot charge you: when the credits or six months run out, the account closes.
3. Enter your address, card and phone. AWS India charges INR 2 to check the card and refunds it.
4. Choose the **Basic** support plan (free).
5. Wait for the activation email. It usually takes minutes, but can take 24 hours, so do this step first.

Already have an account? Use it, if the region menu at the top right offers **Asia Pacific (Mumbai)**.

## Step 2. Lock the account and set an alert

### IAM (Identity and Access Management)

**Why.** The email you signed up with is the **root user**: it can do anything, including close the account. You
protect it and then work as a normal admin user.
**Where else.** Every AWS setup uses IAM: giving a teammate read-only access, or letting one program read one folder.

1. Top-right menu > **Security credentials** > **Assign MFA device** > **Authenticator app**. Scan the code with
   Google or Microsoft Authenticator.
2. Search **IAM** > **Users** > **Create user**. Name it `admin` and tick console access.
3. **Attach policies directly** > `AdministratorAccess` > create.
4. Save the sign-in link and password. Sign out, sign in as `admin`, and add MFA for this user too.

### AWS Budgets

**Why.** Cloud charges add up while you are not looking.
**Where else.** Companies set one budget per team or project.

Search **Budgets** > **Create budget** > **Use a template** > **Monthly cost budget** > amount `40`, your email.

### Region

A region is a group of data centres in one place. Set the top-right menu to **Asia Pacific (Mumbai) ap-south-1**, and
check it whenever something you made seems to be missing. It is close to the users and keeps the files in India.

## Step 3. S3: the file store

**Why.** Files on the server's disk disappear with the server. S3 keeps them separately, with copies in several data
centres. The app already supports it (`STORAGE_BACKEND=s3`).
**Where else.** Website images, backups, app uploads, and data for analytics.
**Words to know.** A *bucket* is the container, an *object* is a file, a *key* is its path.

1. Search **S3** > **Create bucket**. The name must be unique in the world, for example `ipo-copilot-demo-7421`.
2. Keep **Block all public access** on. Set **Bucket Versioning** to **Enable** (old copies survive an overwrite).
3. Create the bucket and open it. Make a folder `deploy`, and inside it a folder `tonbo`.
4. Upload `ipo-copilot.tar.gz` into `deploy/`, and the six PDFs into `deploy/tonbo/`.

## Step 4. IAM role: the server's ID card

**Why.** The server must read and write the bucket. Storing a password on it is risky, because a copied password works
from anywhere. A **role** gives the server temporary keys that AWS replaces automatically.
**Where else.** Any AWS service that calls another, such as a Lambda function reading a database.

1. **IAM** > **Policies** > **Create policy** > **JSON**. Paste [iam-policy.json](iam-policy.json), replace
   `YOUR-BUCKET` (twice), and name it `ipo-copilot-s3`. It allows only this bucket, and never deleting.
2. **IAM** > **Roles** > **Create role** > **AWS service** > use case **EC2**.
3. Attach `ipo-copilot-s3` and `AmazonSSMManagedInstanceCore` (this one allows the browser terminal in step 6).
4. Name it `ipo-copilot-server`.

## Step 5. EC2: the server

**Why.** EC2 (Elastic Compute Cloud) rents a computer by the second. Our API needs LibreOffice, Tesseract, several GB
of memory and runs of about 10 minutes, so a full computer fits better than a small serverless function.
**Where else.** Websites, game servers, machine learning on GPU machines, any software that needs a whole computer.

**EC2** > **Launch instance**:

| Setting | Value | Why |
| --- | --- | --- |
| Name | `ipo-copilot` | |
| Image (AMI) | **Ubuntu Server 24.04 LTS**, 64-bit (x86) | The operating system |
| Instance type | `m7i-flex.large` | 8 GB memory; allowed on the Free plan |
| Key pair | **Proceed without a key pair** | We use the browser terminal, so there is no key to lose |
| Network > Edit > Auto-assign public IP | Enable | The server must download packages |
| Firewall | **Create security group**, name `ipo-copilot-web`, and **remove the SSH rule** | No one can connect in yet |
| Storage | 30 GB, gp3 | The Docker images need the space |
| Advanced > IAM instance profile | `ipo-copilot-server` | The ID card from step 4 |
| Advanced > Metadata version | V2 only | The safer way to hand out the role's keys |
| Advanced > Metadata response hop limit | **2** | **Do not skip.** With 1, the app inside Docker cannot get its S3 keys |

Launch, then wait until the status checks pass (about 3 minutes).

## Step 6. Systems Manager: open a terminal and install

**Why.** Session Manager opens a terminal in your browser. The server calls out to AWS, so no port is open to
the internet, and attackers have no login page to guess at.
**Where else.** Patching hundreds of servers at once, running one command on all of them, keeping a log of who logged in.

Select the server > **Connect** > **Session Manager** > **Connect**. If it is greyed out, wait five minutes.

Paste these, with your bucket's name in the first line:

```bash
sudo -i                                  # become the administrator
BUCKET=ipo-copilot-demo-7421             # <-- your bucket
snap install aws-cli --classic           # the AWS command line tool
aws s3 cp s3://$BUCKET/deploy/ipo-copilot.tar.gz /tmp/    # works because of the role
mkdir -p /opt/ipo-copilot
tar -xzf /tmp/ipo-copilot.tar.gz -C /opt/ipo-copilot
cd /opt/ipo-copilot
bash infra/aws/setup.sh $BUCKET
```

`setup.sh` installs Docker, makes a random database password, makes the **site password**, then builds and starts
three containers. **Write down the site password when it appears.** The user name is `cipher`.

Check it. It should print `{"status":"ok",...}`:

```bash
curl -u cipher:THE-PASSWORD http://localhost/health
```

## Step 7. Load the demo case

```bash
nohup bash infra/aws/seed.sh > /root/seed.log 2>&1 &
tail -f /root/seed.log                   # Ctrl+C stops watching, not the load
```

`nohup` keeps the load running if the browser tab closes. It takes about 10 minutes and should end with
`fingerprint 0e97fc4bd82b0a34 (as expected)`: the same result as on the laptop.

## Step 8. Elastic IP: a fixed address

**Why.** A server gets a new address each time it is stopped and started, which would break step 9.
**Where else.** When a partner's firewall allows only known addresses.

1. **EC2** > **Elastic IPs** > **Allocate Elastic IP address** > **Allocate**.
2. Select it > **Actions** > **Associate** > choose `ipo-copilot`.
3. Open the server's page and copy its **Public DNS** (`ec2-…ap-south-1.compute.amazonaws.com`).

## Step 9. Open the gate to CloudFront, then create it

**Why CloudFront.** Browsers mark a plain `http://` site as "Not secure". CloudFront gives an `https://` address with
a certificate and no domain to buy, and it hides the server.
**Where else.** It is mainly a content delivery network: it keeps copies of videos, images and websites in hundreds of
cities so they load fast. We turn that caching off, because our pages are private.

**First, the security group.** **EC2** > **Security Groups** > `ipo-copilot-web` > **Edit inbound rules** > **Add rule**:
type **HTTP**, source **Custom**, and choose the prefix list `com.amazonaws.global.cloudfront.origin-facing`. Only
CloudFront can now reach the server.

**Then CloudFront** > **Create distribution**:

| Setting | Value |
| --- | --- |
| Plan, if asked | **Pay as you go** (the flat-rate plans are not open to Free Tier accounts) |
| Type | Single website or app |
| Origin type | **Other**, with the Public DNS from step 8 |
| Origin protocol | **HTTP only**, port 80 |
| Response timeout | 60 seconds |
| Viewer protocol policy | Redirect HTTP to HTTPS |
| Allowed HTTP methods | **GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE** (otherwise every button in the app fails) |
| Cache policy | **CachingDisabled** |
| Origin request policy | **AllViewer** (otherwise the password never reaches nginx and it keeps asking) |
| Web application firewall | Do not enable (it costs extra) |

If some of these are not shown, create the distribution, then set them under its **Origins** and **Behaviors** tabs.

Wait until **Last modified** shows a date (about 5 to 10 minutes). Your site is the **Distribution domain name**:
`https://d….cloudfront.net`.

> **"Your account must be verified before you can add new CloudFront resources"?** This is common on new accounts.
> Open **Support** > **Create case** > **Account and billing** and paste the message. People report waits from hours
> to days. Until then, add an inbound HTTP rule with source **My IP** and open `http://` plus the Public DNS. That
> works only from your own network and is not encrypted, so remove the rule once CloudFront works.

### Step 9b. No CloudFront yet? HTTPS on the server itself

**Why.** New accounts can wait days for CloudFront. This gives an `https://` link without it. A small program, **Caddy**,
gets a free certificate from Let's Encrypt and renews it. The name comes from sslip.io, a free service that points
`13-0-0-1.sslip.io` at the address `13.0.0.1`. The difference: visitors reach the server directly, not through CloudFront.

1. Do step 8 first: the address must be fixed.
2. **EC2** > **Security Groups** > `ipo-copilot-web` > **Edit inbound rules**. Have exactly two rules: **HTTP** and
   **HTTPS**, both with source **Anywhere-IPv4**. Delete any other rule.
3. Upload the new `ipo-copilot.tar.gz` to `deploy/`, then on the server (after `sudo -i`):

```bash
BUCKET=ipo-copilot-demo-7421             # <-- your bucket
aws s3 cp s3://$BUCKET/deploy/ipo-copilot.tar.gz /tmp/ && tar -xzf /tmp/ipo-copilot.tar.gz -C /opt/ipo-copilot
bash /opt/ipo-copilot/infra/aws/https.sh
```

It prints two links marked `READY`. Share the sslip.io one; the other is a spare.

**To move to CloudFront later:** in `infra/aws`, run `docker compose down`, delete the `COMPOSE_FILE` and `HTTP_PORT`
lines from `.env`, run `docker compose up -d`, and put back the single security group rule from step 9.

## Step 10. Test it like a user

1. Open the address in a private window. It must ask for the password **before** showing anything.
2. Sign in as `cipher`, choose **Demo Analyst**, and open the Tonbo case.
3. Click a value and check that the RHP page opens with the box drawn on it.
4. As **Demo Reviewer**, open the audit trail and press **Verify**.
5. With CloudFront only: open `http://` plus the Public DNS. It must **not** load.
6. In S3, a `documents/` folder has appeared in the bucket.

Share the address and site password only with your team and the judges, and not in the repo. The app's own sign-in lets
a visitor pick any role, so this password is the only real protection.

## Step 11. Daily use

| Task | How |
| --- | --- |
| Save money | EC2 > select the server > **Instance state** > **Stop**. Nothing is lost |
| Start again | **Start instance**, wait 3 minutes. Same address, same data |
| Put up new code | Run `package.ps1`, upload to `deploy/` again, then repeat step 6 from `BUCKET=…`. Passwords and data stay |
| See errors | `cd /opt/ipo-copilot/infra/aws && docker compose logs --tail 100 api` |
| Change the site password | Delete `infra/aws/var/htpasswd`, run `setup.sh` again, then `docker compose restart gateway` in `infra/aws` |
| Turn the AI on (Groq, Public documents only) | Add `LLM_PROVIDER=groq`, `GROQ_API_KEY`, `LLM_TEXT_MODEL` and `LLM_VISION_MODEL` to `infra/aws/.env`, then `docker compose up -d` in `infra/aws`. Steps: `docs/briefs/k10-redeploy-with-ai.md`. Remove the key to turn it off |

### Delete everything after the hackathon

Order matters, because a leftover item keeps costing money:

1. CloudFront: **Disable**, wait, then **Delete**.
2. EC2: **Terminate** the server. This deletes its disk and the database.
3. Elastic IPs: **Release** it.
4. S3: **Empty** the bucket, then **Delete** it.
5. Look at **Billing** two days later to confirm that nothing is still charging.

## If something goes wrong

| You see | Likely cause |
| --- | --- |
| Session Manager is greyed out | The role is missing, or lacks `AmazonSSMManagedInstanceCore`. Fix it, then reboot the server |
| `Unable to locate credentials` in the API log | Hop limit is 1. EC2 > **Actions** > **Instance settings** > **Modify instance metadata options** > 2 |
| `AccessDenied` or `403` for S3 | The bucket name in the policy is wrong, or `s3:ListBucket` is missing |
| Seed says `source files missing` | A PDF is missing from `deploy/tonbo/`, or has another name |
| CloudFront shows 504 | The security group rule is missing, the server is stopped, or the Public DNS is wrong |
| CloudFront shows 502 | The origin protocol is not HTTP only |
| The password box keeps returning | The origin request policy is not `AllViewer` |
| Pages open but buttons fail with 403 | Allowed methods are only GET and HEAD |

## 12. What a bank would run instead

| Demo | Production | What it is, and where else it is used |
| --- | --- | --- |
| PostgreSQL in a container | **RDS** | Managed database with backups and a standby copy. Any app with tables: shops, HR, bookings |
| Docker on one EC2 server | **ECR + ECS Fargate** | A private image store, and containers without servers to look after. Web APIs, batch jobs |
| Background task in the API | **SQS + workers** | A waiting line between programs, so a crash loses no job. Orders, emails, video processing |
| Shared password and role picker | **Cognito** | Real sign-in with accounts and groups. Mobile and web apps |
| One server behind CloudFront | **Application Load Balancer** | Spreads visitors over several servers. Any busy site |
| Settings file on the server | **Secrets Manager** | Stores and replaces passwords. Database logins, API keys |
| Reading logs by hand | **CloudWatch** | Logs, graphs and alarms. Alerts for every AWS service |
| Tesseract | **Textract** | Reads text and tables from scans. Invoices, forms, ID cards |

Two more limits of this demo: traffic between CloudFront and the server is not encrypted, and the database has no
backup. Both are acceptable for public and simulated data, and neither is for a bank.
