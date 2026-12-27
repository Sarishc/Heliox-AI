export const GUIDES = "https://github.com/Sarishc/Heliox-AI/blob/main/docs/integrations";

const ACCESS = {
  nebius: (
    <ul className="list-disc pl-5">
      <li>The periodic billing export turned on in the Nebius console, in FOCUS format</li>
      <li>A service account with the role storage.viewer on the export bucket, and an access key for it</li>
    </ul>
  ),
  coreweave: (
    <ul className="list-disc pl-5">
      <li>The FOCUS billing export, a preview that CoreWeave support turns on for your organization</li>
      <li>An API access token of a user with the Billing Viewer role</li>
    </ul>
  ),
  aws: (
    <>
      <p>An access key of a user with only this IAM policy:</p>
      <pre className="mt-2 overflow-x-auto rounded border p-3 text-xs">
        {JSON.stringify(
          { Version: "2012-10-17", Statement: [{ Effect: "Allow", Action: ["ce:GetCostAndUsage"], Resource: "*" }] },
          null,
          2
        )}
      </pre>
    </>
  ),
  gcp: (
    <>
      <p>A service account with two roles:</p>
      <ul className="mt-1 list-disc pl-5">
        <li>BigQuery Data Viewer on the billing dataset</li>
        <li>BigQuery Job User on the project</li>
      </ul>
    </>
  ),
  azure: <p>An app registration with the role Cost Management Reader on each subscription.</p>,
};

/** What to set up in the cloud account first. The guides say the same; backend/app/integrations/access.py decides it. */
export function AccessNeeded({ cloud }: { cloud: keyof typeof ACCESS }) {
  return (
    <details className="mb-6 rounded border border-border p-3 text-sm text-gray-700">
      <summary className="cursor-pointer font-medium">What access does Heliox need?</summary>
      <div className="mt-2">
        <p className="mb-2">Heliox only reads costs. It can&apos;t change anything in your account.</p>
        {ACCESS[cloud]}
        <a
          href={`${GUIDES}/${cloud}.md`}
          target="_blank"
          rel="noopener noreferrer"
          className="mt-2 inline-block text-brand-600 hover:underline"
        >
          Setup guide
        </a>
      </div>
    </details>
  );
}
