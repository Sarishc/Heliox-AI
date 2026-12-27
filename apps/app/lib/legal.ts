/** Who runs this Heliox, as named in the terms and the privacy notice. Fixed when the app is built. */
export const LEGAL = {
  name: process.env.NEXT_PUBLIC_LEGAL_NAME || "",
  email: process.env.NEXT_PUBLIC_LEGAL_EMAIL || "",
  law: process.env.NEXT_PUBLIC_LEGAL_LAW || "",
  updated: "December 27, 2026",
};

/** Until the operator is named, the pages say that they are drafts: nobody could be held to them. */
export const LEGAL_IS_DRAFT = !(LEGAL.name && LEGAL.email && LEGAL.law);
