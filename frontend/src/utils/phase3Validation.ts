/** Client-side validation helpers mirroring Phase 3A-1 backend rules. */

export interface CentreFormValues {
  centre_code: string;
  name: string;
  address: string;
  city: string;
  state: string;
  country: string;
  postal_code: string;
  contact_person: string;
  contact_email: string;
  contact_phone: string;
}

const CENTRE_CODE_RE = /^[A-Z0-9_-]{2,32}$/;
const POSTAL_RE = /^[A-Z0-9][A-Z0-9 -]{1,18}[A-Z0-9]$/;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const PHONE_E164_LIKE_RE = /^\+[1-9]\d{6,14}$/;

export function validateCentreForm(
  values: CentreFormValues,
  options: { requireCode?: boolean } = { requireCode: true }
): Record<string, string> {
  const errors: Record<string, string> = {};

  if (options.requireCode !== false) {
    const code = values.centre_code.trim().toUpperCase();
    if (!CENTRE_CODE_RE.test(code)) {
      errors.centre_code =
        "Centre code must be 2-32 characters (A-Z, 0-9, '-', '_').";
    }
  }

  const textRules: Array<[keyof CentreFormValues, string, number, number]> = [
    ["name", "Centre name", 3, 160],
    ["address", "Address", 5, 255],
    ["city", "City", 2, 100],
    ["state", "State", 2, 100],
    ["country", "Country", 2, 100],
    ["contact_person", "Contact person", 2, 120],
  ];
  for (const [key, label, minLen, maxLen] of textRules) {
    const cleaned = values[key].trim().replace(/\s+/g, " ");
    if (cleaned.includes("<") || cleaned.includes(">")) {
      errors[key] = `${label} cannot contain '<' or '>'.`;
    } else if (cleaned.length < minLen || cleaned.length > maxLen) {
      errors[key] = `${label} must be ${minLen}-${maxLen} characters.`;
    }
  }

  const postal = values.postal_code.trim().toUpperCase().replace(/\s+/g, " ");
  if (!POSTAL_RE.test(postal)) {
    errors.postal_code = "Postal code must be 3-20 alphanumeric, space, or hyphen chars.";
  }

  const email = values.contact_email.trim();
  if (!EMAIL_RE.test(email) || email.length > 254) {
    errors.contact_email = "Enter a valid contact email address.";
  }

  const compactPhone = values.contact_phone.trim().replace(/[\s()-]/g, "");
  if (!PHONE_E164_LIKE_RE.test(compactPhone)) {
    errors.contact_phone =
      "Use international format with country code (e.g. +919876543210).";
  }

  return errors;
}

export function isValidIanaTimezone(tz: string): boolean {
  const trimmed = tz.trim();
  if (!trimmed) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: trimmed });
    return true;
  } catch {
    return false;
  }
}

export function getDateInTimezone(isoUtc: string, tz: string): string | null {
  try {
    const dt = new Date(isoUtc);
    if (Number.isNaN(dt.getTime())) return null;
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(dt);
  } catch {
    return null;
  }
}

export function formatInTimezone(isoUtc: string, tz: string): string {
  try {
    const dt = new Date(isoUtc);
    if (Number.isNaN(dt.getTime())) return isoUtc;
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(dt);
  } catch {
    return isoUtc;
  }
}

export function validateScheduleInputs(params: {
  title: string;
  timezone: string;
  examDate: string;
  startUtcIso: string;
  endUtcIso: string;
  durationMinutes: number;
  requireFuture?: boolean;
}): Record<string, string> {
  const errors: Record<string, string> = {};
  const title = params.title.trim().replace(/\s+/g, " ");
  if (title.includes("<") || title.includes(">")) {
    errors.title = "Title cannot contain '<' or '>'.";
  } else if (title.length < 3 || title.length > 200) {
    errors.title = "Title must be 3-200 characters.";
  }

  if (!isValidIanaTimezone(params.timezone)) {
    errors.timezone = "Enter a valid IANA timezone (e.g. Asia/Kolkata, UTC).";
  }

  const startMs = Date.parse(params.startUtcIso);
  const endMs = Date.parse(params.endUtcIso);
  if (Number.isNaN(startMs)) {
    errors.start_utc = "Enter a valid UTC start timestamp.";
  } else if (params.requireFuture !== false && startMs <= Date.now()) {
    errors.start_utc = "Exam start time must be in the future.";
  }

  if (Number.isNaN(endMs)) {
    errors.end_utc = "Enter a valid UTC end timestamp.";
  } else if (!Number.isNaN(startMs) && endMs <= startMs) {
    errors.end_utc = "End time must be strictly after start time.";
  }

  if (
    !Number.isInteger(params.durationMinutes) ||
    params.durationMinutes < 1 ||
    params.durationMinutes > 1440
  ) {
    errors.duration_minutes = "Duration must be between 1 and 1440 minutes.";
  } else if (!Number.isNaN(startMs) && !Number.isNaN(endMs) && endMs > startMs) {
    const actualMins = Math.round((endMs - startMs) / 60000);
    if (actualMins !== params.durationMinutes) {
      errors.duration_minutes = `Duration (${params.durationMinutes} min) must equal end - start (${actualMins} min).`;
    }
  }

  if (!errors.timezone && !Number.isNaN(startMs) && params.examDate) {
    const localDate = getDateInTimezone(params.startUtcIso, params.timezone.trim());
    if (localDate && localDate !== params.examDate) {
      errors.exam_date = `Exam date (${params.examDate}) must match start time local date (${localDate}) in ${params.timezone}.`;
    }
  } else if (!params.examDate) {
    errors.exam_date = "Exam date is required.";
  }

  return errors;
}

export const COMMON_IANA_TIMEZONES = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Singapore",
  "Australia/Sydney",
];
