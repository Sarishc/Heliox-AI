# Connect Azure

Heliox reads daily costs from Azure Cost Management. It can't change anything in your subscriptions.

1. In **Microsoft Entra ID → App registrations**, create a registration for Heliox. Note the tenant ID and the client ID.
2. Under **Certificates & secrets**, create a client secret and copy its **value**. Note when it expires.
3. On each subscription, open **Access control (IAM)** and give the registration the role **Cost Management Reader**.

   If you prefer a custom role, this is all that Heliox needs:

   ```json
   {
     "Name": "Heliox cost reader",
     "IsCustom": true,
     "Description": "Run cost queries",
     "Actions": ["Microsoft.CostManagement/query/action", "Microsoft.CostManagement/query/read"],
     "AssignableScopes": ["/subscriptions/YOUR-SUBSCRIPTION-ID"]
   }
   ```
4. In Heliox, open **Settings → Integrations → Connect Azure**, enter the values and choose **Test connection**. The test checks every subscription that you list.

A new role can take a few minutes to work.

## If the test fails

| Message | What to do |
|---|---|
| The client secret is wrong | Enter the secret's value, not its ID. |
| The client secret has expired | Create a new one and update the connection. |
| Azure doesn't know this client ID / tenant ID | Check both IDs on the registration's overview page. |
| The app registration lacks the permission `Microsoft.CostManagement/query/action` | Give it Cost Management Reader on the subscription that the message names. |
