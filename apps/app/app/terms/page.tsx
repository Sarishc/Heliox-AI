import type { Metadata } from "next";
import Link from "next/link";
import { CONTACT, LAW, LegalPage, OPERATOR } from "@/components/legal/LegalPage";

export const metadata: Metadata = { title: "Terms of service | Heliox" };

export default function TermsPage() {
  return (
    <LegalPage
      title="Terms of service"
      intro={`These terms are an agreement between ${OPERATOR} ("we") and you, and the organization you use Heliox for. By creating an account you accept them, and confirm that you may do so for that organization.`}
      sections={[
        {
          title: "The service",
          text: [
            "Heliox shows what your GPUs cost and how they are used, from data that you connect or upload. Forecasts, idle time and possible savings are estimates. Check them before you make a purchase, cancel a commitment or bill someone.",
            "Heliox is new and changes often. Features marked as a pilot or preview may change or end. We may also need to interrupt the service for maintenance, and we don't promise a level of availability unless we agreed on one with you in writing.",
          ],
        },
        {
          title: "Your account",
          text: [
            "Give a working email address, keep your password and API keys secret, and tell us soon if you think someone else has them. You are responsible for what the members of your team do in Heliox. You must be at least 18.",
          ],
        },
        {
          title: "Your data",
          text: [
            "Your data stays yours. You allow us to store and process it to run Heliox for you, to keep it secure and to help you when you ask. We don't sell it, and we don't use it to train AI models.",
            "Only send data you are allowed to share. Heliox doesn't need the content of prompts, health records or payment card numbers, so please don't send any.",
            <>
              How we handle personal data is in the <Link className="text-foreground underline underline-offset-4" href="/privacy">privacy notice</Link>.
            </>,
          ],
        },
        {
          title: "Stopping idle GPUs",
          text: [
            "Auto-stop is off until an admin of your team sets it up and approves it. It then stops workloads in your own cluster by the rules you chose. Test it first on workloads that you can afford to lose: work that wasn't saved may be gone.",
          ],
        },
        {
          title: "Fair use",
          text: [
            "Don't break the law with Heliox, try to reach other teams' data, disturb the service, get around its limits, or resell it without our agreement. If you find a security problem, tell us before you tell others. We may suspend an account that puts others at risk, and will explain why.",
          ],
        },
        {
          title: "Paying",
          text: [
            "Pilots are free unless we agreed otherwise. Before anything costs money we show you the price, and you decide. Fees for a paid plan are due in advance and exclude taxes. You can cancel for the end of the period you paid for.",
          ],
        },
        {
          title: "Ending",
          text: [
            "You can stop at any time. A team owner can download the team's data and delete the team under Settings. We may end the agreement with 30 days' notice, or at once if you seriously break these terms. You can still export your data during that notice.",
          ],
        },
        {
          title: "Liability",
          text: [
            "Heliox is provided as it is. As far as the law allows, we give no other warranties, and neither side is liable for lost profits or for indirect damage. Our total liability in any 12 months is limited to what you paid us in them, or 100 US dollars if that is more.",
            "Nothing here limits liability that the law doesn't allow to be limited, such as for intent or fraud, or takes away rights that you have as a consumer.",
          ],
        },
        {
          title: "Changes and law",
          text: [
            "If we change these terms in a way that matters to you, we email team owners at least 30 days before. If you don't agree, you can leave before the change applies.",
            `The law of ${LAW} applies, and its courts decide disputes, unless the law where you live says otherwise.`,
          ],
        },
        { title: "Contact", text: [<>{OPERATOR}, {CONTACT}</>] },
      ]}
    />
  );
}
