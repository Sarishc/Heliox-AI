import type { Metadata } from "next";
import { CONTACT, LegalPage, OPERATOR } from "@/components/legal/LegalPage";

export const metadata: Metadata = { title: "Privacy notice | Heliox" };

function List({ items }: { items: React.ReactNode[] }) {
  return (
    <ul className="list-disc space-y-2 pl-5">
      {items.map((item, index) => (
        <li key={index}>{item}</li>
      ))}
    </ul>
  );
}

export default function PrivacyPage() {
  return (
    <LegalPage
      title="Privacy notice"
      intro={`${OPERATOR} runs Heliox and is responsible for the personal data of the people who have an account. For data that a customer sends to Heliox about its own systems, the customer is responsible and we process it on its behalf.`}
      sections={[
        {
          title: "What we store",
          text: [
            <List
              key="stored"
              items={[
                "Your account: name, email address, a hash of your password (never the password), or your sign-in with Google or your company.",
                "Your teams: which you belong to, your role, invitations, and a log of changes that members make.",
                "What your team sends: cloud costs, GPU use, and jobs and AI requests with their size and duration. These can hold names that your team chose, such as a user's name on a job or your customers' names. Heliox doesn't collect the content of prompts or answers.",
                "Keys to cloud accounts that your team connects, encrypted.",
                "Technical records: our server and security logs, which can hold network addresses.",
                "What you write to us when you report a problem.",
              ]}
            />,
          ],
        },
        {
          title: "Why",
          text: [
            "To provide Heliox under our agreement with you, to send the messages it needs (confirming your address, resetting a password, and alerts and reports that your team turned on), and, in our legitimate interest, to keep it secure and fix faults. We don't show ads, sell personal data, or use your data to train AI models.",
          ],
        },
        {
          title: "Who receives it",
          text: [
            "The members of your team see your name, email address and role. Beyond that, only companies that run parts of Heliox for us receive data, and only for that: our hosting and backup storage, and our email service. If your team turns them on, also Slack for alerts and Stripe for payments. Ask us for the current list and where they are.",
            "We also give data to authorities if the law obliges us to. Where data leaves your country, we rely on the safeguards that its law requires.",
          ],
        },
        {
          title: "How long",
          text: [
            <List
              key="kept"
              items={[
                "Your team's data: until an owner deletes the team. It can be restored for 30 days, and is then erased.",
                "Backups: up to 30 days after that.",
                "Your account: until you ask us to delete it. An account can belong to several teams, so it isn't erased with a team.",
                "Records that the law makes us keep, such as invoices: as long as it says.",
              ]}
            />,
          ],
        },
        {
          title: "Cookies",
          text: [
            "Only what Heliox needs to work: one cookie keeps you signed in, one protects forms from misuse, and one remembers the team you chose. Your browser also remembers whether you prefer light or dark. There are no advertising or tracking cookies.",
          ],
        },
        {
          title: "Security",
          text: [
            "Connections are encrypted, backups and cloud keys are encrypted, and each team's data is kept apart from the others'. No system is perfectly safe. If personal data of yours is affected by an incident, we tell you and the authorities as the law requires.",
          ],
        },
        {
          title: "Your rights",
          text: [
            <>
              You can ask for a copy of your data, and have it corrected, deleted or moved, or object to how we use it. Write to{" "}
              {CONTACT}: we answer within 30 days. Depending on where you live, you can also complain to your data protection
              authority.
            </>,
          ],
        },
        {
          title: "Changes",
          text: ["We update this page when something changes, and email team owners if it matters to them."],
        },
      ]}
    />
  );
}
