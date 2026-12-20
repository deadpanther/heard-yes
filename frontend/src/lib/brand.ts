/**
 * Caller-page wording for the configured business. Set NEXT_PUBLIC_BUSINESS_PROFILE to the
 * backend's BUSINESS_PROFILE at build time; the clinic is the default. Staff views use the same brand.
 */
export type Brand = {
  businessName: string;
  clinical: boolean;
  contactLabel: string;
  title: string;
  description: string;
  homeLabel: string;
  wordmark: string;
  wordmarkSubtitle: string;
  headerLabel: string;
  hoursPrompt: string;
  tagline: string;
  disclaimer: string;
  records: string;
  followUp: string;
};

const BRANDS: Record<string, Brand> = {
  clinic: {
    businessName: "Meridian Health", clinical: true, contactLabel: "Patient",
    title: "Meridian Health – Virtual Front Desk",
    description:
      "Manage appointments with the Meridian Health virtual front desk. Type or talk to book, reschedule, or cancel a visit.",
    homeLabel: "Meridian Health home",
    wordmark: "meridian",
    wordmarkSubtitle: "HEALTH",
    headerLabel: "Patient services",
    hoursPrompt: "Where are your clinics, and what are your opening hours?",
    tagline: "Care, with a human touch.",
    disclaimer:
      "This assistant helps with appointments and does not provide medical advice. For urgent care, contact your clinic directly.",
    records: "the clinic’s records",
    followUp: "Contact your clinic directly for follow-up.",
  },
  salon: {
    businessName: "Lumen Salon", clinical: false, contactLabel: "Client",
    title: "Lumen Salon – Virtual Front Desk",
    description:
      "Manage appointments with the Lumen Salon virtual front desk. Type or talk to book, reschedule, or cancel a visit.",
    homeLabel: "Lumen Salon home",
    wordmark: "lumen",
    wordmarkSubtitle: "SALON",
    headerLabel: "Client services",
    hoursPrompt: "Where are your salons, and what are your opening hours?",
    tagline: "Style, with a human touch.",
    disclaimer:
      "This assistant helps with appointments and does not provide medical advice. For a reaction to a treatment, seek medical care.",
    records: "the salon’s records",
    followUp: "Contact the salon directly for follow-up.",
  },
  restaurant: serviceBrand({ name: "Juniper Table", wordmark: "juniper", subtitle: "TABLE", contact: "Guest",
    tagline: "A warm welcome starts here.",
    scope: "Arrange a reservation request with our hosts. Staff confirm tables, party size and seating; ask staff about food allergies." }),
  bar: serviceBrand({ name: "Lantern Social", wordmark: "lantern", subtitle: "SOCIAL", contact: "Guest",
    tagline: "Plan your next gathering.",
    scope: "Arrange reservation requests and event discussions. Staff confirm capacity, admission and identification requirements at the venue." }),
  school: serviceBrand({ name: "Cedar Grove School", wordmark: "cedar grove", subtitle: "SCHOOL", contact: "Visitor",
    tagline: "A welcoming start to your school visit.",
    scope: "Arrange admissions visits, tours and meetings. Use the school’s authenticated process for pupil records and guardian permissions." }),
  university: serviceBrand({ name: "Northbridge University", wordmark: "northbridge", subtitle: "UNIVERSITY", contact: "Visitor",
    tagline: "Find your next step on campus.",
    scope: "Arrange advising, tours and administrative appointments. Admissions decisions and protected student records require authorized university staff." }),
};

function serviceBrand({ name, wordmark, subtitle, contact, tagline, scope }: {
  name: string; wordmark: string; subtitle: string; contact: string; tagline: string; scope: string;
}): Brand {
  return { businessName: name, clinical: false, contactLabel: contact,
    title: `${name} – Virtual Front Desk`, description: `${name} public front desk. ${scope}`,
    homeLabel: `${name} home`, wordmark, wordmarkSubtitle: subtitle, headerLabel: `${contact} services`,
    hoursPrompt: "Where are you located, and what are your opening hours?", tagline, disclaimer: scope,
    records: "the administrative booking records", followUp: `Contact ${name} staff directly for follow-up.` };
}

export function brandFor(profile: string | undefined): Brand {
  return BRANDS[profile ?? "clinic"] ?? BRANDS.clinic;
}

export const brand = brandFor(process.env.NEXT_PUBLIC_BUSINESS_PROFILE);
