# What's new

<!--
The page /whats-new shows this file. Newest month first, one line for each change that a customer can notice:
- **What they can do now.** A sentence or two about it.
Leave out internal work and security details.
-->

## December 2026

- **Upload big bills, compressed.** The CSV upload takes `.csv.gz` files, so a month with 100,000 lines fits. It also tells you when refunds were left out of a day.
- **Cloud bills are read more exactly.** Azure "P4" disks and AWS "t4g" machines no longer count as GPUs, and AWS "g3" machines do. Upload a FOCUS bill again to correct it.
- **Terms and privacy.** Both are linked from the sign-in and sign-up pages.
- **See your profit per customer.** Send your AI requests with a customer ID and enter what each customer pays. Heliox shares out your GPU bill and API model costs, and puts customers that lose you money at the top.
- **Stop idle GPUs with one click.** When GPUs sit idle, Heliox asks in Slack or by email. A team admin approves, the workload is scaled to zero in your cluster, and you can start it again any time. It is off until you turn it on.
- **Shared GPUs and Slurm.** Heliox measures GPUs that are split with MIG or shared by several pods, and splits their cost between Kubernetes namespaces. On Slurm, it reads your jobs and splits spend by job and account.
- **See which prepaid GPUs go unused.** The reservations page shows what each day of a GPU reservation was used for. Heliox warns you by Slack or email when one sits unused, and before it ends.
- **Connect Nebius and CoreWeave.** Heliox imports their GPU costs every hour. For any other cloud, upload its bill in the FOCUS format on the integrations page.
- **A new look.** The overview has a daily spend line that runs on into the forecast, and a calendar that shows which days cost the most. Every page follows, on dark and light.
- **See what sits idle first.** The overview shows how much of the period's spend paid for idle GPUs, and what the month is expected to cost.
- **Send jobs through the API.** Your pipeline can report jobs directly, so spend is split by model and project without a file upload.
- **One name per GPU.** "p5.48xlarge" on a bill, "NVIDIA H100" from the agent and "h100" in a job now count as the same GPU.
- **Steadier forecasts.** A single expensive day no longer raises the forecast for the weeks after it.
- **Budgets say what is wrong.** The budget form takes warning levels as percentages and explains anything it can't save.
- **One cost per model, on every page.** Budgets for one project or environment, the finance breakdown and experiments now split the bill by hours times GPUs, like the dashboard. A budget whose GPUs have no usage data may show a different amount than before.
- **Switch teams when you sign in through your company.** If you belong to several teams, the team menu now lists them all. A team that has its own company sign-in still asks you to use it.
- **A monthly value report by email.** Teams with email alerts on get last month's spend and realized savings on the 1st.
- **Advice on failed and forgotten jobs.** Recommendations point out GPU time lost to repeated failures, and jobs still running after two days.
- **Confirm your email to invite people.** Until you open the link we send when you sign up, you can look around Heliox but not invite people, create API keys or connect cloud accounts.
- **Report a problem.** The menu has a form that reaches support with the page you were on, so you don't have to describe where it went wrong.
- **See how each figure is calculated.** Every headline figure has a "How is this calculated?" link that explains it in plain words.
- **See what each project costs.** The overview ranks your projects by GPU cost over the last 30 days, using the project name your jobs carry. It replaces the list of teams, which was always empty.
- **Costs follow the number of GPUs.** A job can now say how many GPUs it runs on (`gpu_count`), and it gets its share of the bill by hours times GPUs. Jobs that don't say count as one, as before. Reports now split costs between models the same way as the dashboard.
- **Costs in other currencies are refused, not mixed in.** Heliox counts in US dollars. If a cloud account, CSV or API request uses another currency, you now get a clear message instead of a total that is wrong.
- **See which API keys need attention.** Settings shows when each key was last used, when it expires and who created it, and warns you about keys made by people who have left the team. New keys can have an expiry date, and you get a reminder a week before.
- **Download or delete your team's data.** Owners can download everything Heliox stores for their team and delete the team from Settings. A deletion can be undone for 30 days, then the data is erased for good.
- **Try Heliox with sample data.** A new workspace can load a made-up month of GPU costs and jobs with one click. It is labelled on every page and disappears when your own data arrives.
- **Upload costs as a CSV.** Team admins can add costs without connecting a cloud account. Rows with a problem are listed with the reason, and uploading a file again doesn't count it twice.
- **Compare with your invoice.** Bill Reconciliation puts Heliox's monthly totals next to your provider's invoice and flags differences above 1%.
- **See what drove a spike.** Spend spike alerts name the resource and what changed.
- **Savings so far.** The Recommendations page adds up what you have saved by following its advice.
- **Clearer recommendations.** Each one shows its evidence, how sure Heliox is, the monthly saving and the next steps.
- **Know how current your data is.** The dashboard shows the date its figures run through, and Integrations shows the state of every connection and warns when a source stops sending data.
- **One message for each exceeded budget.** Each channel that you set up, Slack or email, gets one message, not several.
- **Sign in with Google.** Link your Google account in Settings to sign in with it.
- **Reports and Alerts in the menu.** Both pages are now easy to find, and links to shared reports open on the web app.

## October 2026

- **An API key on the free plan.** Free teams get one key for sending usage data.
- **Idle cost against real capacity.** Waste is measured against the GPUs you actually have.
