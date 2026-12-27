# Connect CoreWeave

Heliox reads your usage from CoreWeave's FOCUS billing API. It can't change anything in your account.

The API is a preview. It covers CoreWeave Kubernetes Service (CKS) and reports **GPU-hours, not dollars**, so you enter the prices from your contract.

1. Ask CoreWeave support to turn on the **FOCUS billing export** for your organization.
2. Create an **API access token** as a user with the **Billing Viewer** role.
3. In Heliox, open **Settings → Integrations → Connect CoreWeave** and enter the token and your prices, one per line:

   ```
   h100 4.25
   h100 reservation 2.10
   ```

   The plan is optional: `on-demand`, `reservation`, `spot` or `flex-usage`. A price without a plan applies to all others.
4. Choose **Test connection**.

If you use a GPU that has no price, Heliox stops importing and says which one is missing, rather than showing a total that is too low. To change prices, remove the connection and add it again: earlier days keep their old price.

CPU, storage and network usage isn't imported from CoreWeave.
