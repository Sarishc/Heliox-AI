# Connect Google Cloud

Heliox reads daily costs from the Cloud Billing export in BigQuery. It can't change anything in your project.

1. In **Billing → Billing export**, turn on the export to BigQuery. Note the project, the dataset and the name of the table, which looks like `gcp_billing_export_v1_0123AB_CDEF45_678901`. The first data can take a day.
2. Create a service account for Heliox and give it two roles:

   | Role | On | For these permissions |
   |---|---|---|
   | BigQuery Data Viewer (`roles/bigquery.dataViewer`) | the billing dataset only | `bigquery.datasets.get`, `bigquery.tables.get`, `bigquery.tables.getData` |
   | BigQuery Job User (`roles/bigquery.jobUser`) | the project | `bigquery.jobs.create` |

   If you prefer a custom role, those four permissions are all that Heliox needs.
3. Create a JSON key for the service account.
4. In Heliox, open **Settings → Integrations → Connect GCP**, paste the key and choose **Test connection**.

Google charges for the data that queries read. A billing export is usually small.

## If the test fails

| Message | What to do |
|---|---|
| Google doesn't accept this service account key | The key was deleted or turned off. Create a new one. |
| The service account lacks the permission `bigquery.jobs.create` | Give it BigQuery Job User on the project, not on the dataset. |
| The service account lacks the permission `bigquery.tables.getData` (or `…tables.get`, `…datasets.get`) | Give it BigQuery Data Viewer on the dataset. |
| Dataset or table wasn't found | Check the names. The table name ends with your billing account ID. |
| The BigQuery API is turned off | Turn it on under **APIs & Services**. |
