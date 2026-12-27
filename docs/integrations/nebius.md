# Connect Nebius

Heliox reads the billing export that Nebius writes to your own bucket. It can't change anything in your account.

1. In the Nebius console, turn on the **periodic billing export** in **FOCUS** format and choose an Object Storage bucket. Nebius writes to it once an hour.
2. Create a service account with the role **storage.viewer** on that bucket.
3. Create an **access key** for the service account. Note its ID and secret.
4. In Heliox, open **Settings → Integrations → Connect Nebius**, enter the values and choose **Test connection**.

Heliox imports finished days (UTC), as amortised cost: a prepaid commitment is spread over the days that use it. Taxes and credits are left out, so the total can differ from your invoice.

## If the test fails

| Message | What to do |
|---|---|
| Nebius doesn't accept this key | Check the key ID and the secret, or create a new key. |
| Nebius refused access | Give the service account `storage.viewer` on the bucket. |
| This bucket doesn't exist in this region | Check the bucket's name and region. |
| Heliox … found no CSV file | Check the folder, or wait an hour for the first file. |
