# Connect AWS

Heliox reads daily costs from AWS Cost Explorer. It can't change anything in your account.

1. Open **Cost Explorer** once in the AWS console, if you never have. The first data appears after about 24 hours.
2. In **IAM**, create a policy with this JSON. It is all that Heliox needs:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["ce:GetCostAndUsage"],
         "Resource": "*"
       }
     ]
   }
   ```

   Cost Explorer doesn't support limits on single resources, so `Resource` has to be `*`.
3. Create a user for Heliox, attach only this policy, and create an access key for it.
4. In Heliox, open **Settings → Integrations → Connect AWS**, enter the key and choose **Test connection**.

To see the costs of a whole organization, create the user in the management account.

AWS charges $0.01 for each Cost Explorer request. A test makes one; a daily sync makes one for each page of results.

## If the test fails

| Message | What to do |
|---|---|
| AWS doesn't know this access key ID | Copy the key ID again. It may have been deleted. |
| The secret access key doesn't belong to this access key ID | Enter the secret again, or create a new key. |
| … needs the permission `ce:GetCostAndUsage` | Attach the policy above to the user that the message names. |
| A policy in AWS forbids … | A rule of your organization (SCP) or a permissions boundary blocks it. Ask its administrator. |
| Cost Explorer isn't turned on | See step 1. |
