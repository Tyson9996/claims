// Classifies a reasoning input's `source` (+ its `variable`) into the SOURCE SYSTEM a reviewer can
// open to verify the value — and the right data area within it. Returns null when the value is the
// agent's own computed output (not verifiable in a source system) or comes from a reference source
// that has no in-app viewer yet. Shared by RecommendationTab (decide whether to show a link) and
// ClaimsWorkspace (perform the navigation) so the two never drift.

export type DataTab = 'claim' | 'member' | 'provider' | 'holds' | 'lines';
export type FeeFile = 'dmepos' | 'rural_zip' | 'pfs';
export type SourceTarget =
  | { system: 'cdid' }
  | { system: 'fee_schedule'; file: FeeFile }
  | { system: 'data'; tab: DataTab }
  | null;

export function classifySource(source: string, variable = ''): SourceTarget {
  const s = (source || '').toLowerCase().trim();
  const v = (variable || '').toLowerCase();
  if (!s) return null;

  // Not verifiable in any openable source: the agent's own computed output, a rule/DLP citation,
  // reference systems with no in-app viewer (Optum PSI, modifier-rate table, third-party pricer),
  // or a hard-coded/code-edit PoC value. These render as plain text, never as a link.
  if (/review|confidence|derived|computed|pricing \(this claim\)|allowed amount|hardcoded|code edit|optum psi|modifier rate table|third-party pricer|prp10 rule|\bdlp\b/.test(s))
    return null;

  // CDID (provider contract) — the real contract workbook. "CDID …", "Provider contract",
  // "Contract on file", "CDID (pricing route)" all point to the contract on file.
  if (/\bcdid\b|contract/.test(s)) return { system: 'cdid' };

  // CMS fee schedule (DMEPOS) — the real workbooks the pricer read from. A DMEPOS price draws on
  // more than one file: the main national rate file, and a rural-ZIP file that decides the
  // rural/non-rural pricing column. Route each value to the file it actually came from.
  if (/fee schedule|dmepos|rural[\s-]?zip|physician|\bpfs\b|\brvu\b/.test(s))
    return {
      system: 'fee_schedule',
      file: /physician|\bpfs\b|\brvu\b/.test(s) ? 'pfs'      // CMS Physician Fee Schedule (rvu26b)
          : /rural|zip/.test(s)                 ? 'rural_zip' // rural-ZIP column file
          :                                       'dmepos',   // main DMEPOS national rate file
    };

  // Member eligibility / benefits / member address (drives fee-schedule locality).
  if (/member|eligib|benefit|copay|deductible|coinsur|moop|out-of-pocket|beneficiary/.test(s) ||
      /\bmember\b|eligib|benefit|copay|deductible|coinsur|moop|beneficiary|\bzip\b/.test(v))
    return { system: 'data', tab: 'member' };

  // Claim / Tapestry / service-line values — route to the sub-tab that actually holds the field.
  // Order matters: provider identity, then service-line attributes, then pend/hold codes, then the
  // claim header as the fallback. Service-line checks come BEFORE pend/hold so "Held line (pending
  // PRP10)" resolves to the line it names, not the holds tab.
  if (/claim|tapestry|service line|pend record|header/.test(s)) {
    if (/provider|vendor|\btin\b|\bnpi\b/.test(v)) return { system: 'data', tab: 'provider' };
    // Dates (date of service, DOS) are claim-header fields — guard before the service-line match
    // so "date of service" doesn't get pulled to the lines tab by the word "service".
    if (/\bdate\b|\bdos\b/.test(v)) return { system: 'data', tab: 'claim' };
    if (/\bcpt\b|hcpcs|procedure|\bservice\b|billed|modifier|\bunit|\brev\b|drug|held line|service line/.test(v))
      return { system: 'data', tab: 'lines' };
    if (/pend|hold/.test(v) || /pend|hold/.test(s)) return { system: 'data', tab: 'holds' };
    return { system: 'data', tab: 'claim' };
  }

  return null;
}
