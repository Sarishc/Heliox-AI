"use client";

import { PageHeader } from "@/components/ui/PageHeader";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import AnomalyCard from "@/components/AnomalyCard";
import SlackWebhookCard from "@/components/SlackWebhookCard";
import EmailAlertsCard from "@/components/EmailAlertsCard";
import WeeklyReportScheduleCard from "@/components/WeeklyReportScheduleCard";
import TestAlertCard from "@/components/TestAlertCard";
import BudgetEventsList from "@/components/BudgetEventsList";

function AlertsContent() {
  return (
    <div className="space-y-6">
      <PageHeader title="Alerts" description="Unusual spend, budget warnings, and where Heliox sends them." />

      <div className="grid gap-6 xl:grid-cols-[1.2fr_1fr]">
        <AnomalyCard />
        <div className="space-y-6">
          <SlackWebhookCard />
          <EmailAlertsCard />
          <WeeklyReportScheduleCard />
          <TestAlertCard />
        </div>
      </div>

      <BudgetEventsList />
    </div>
  );
}

export default function AlertsPage() {
  return (
    <EnterpriseLayout>
      <AlertsContent />
    </EnterpriseLayout>
  );
}
