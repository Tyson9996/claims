// POC demo scope: only the PRIMARY MAS7012 claim is shown across the whole frontend — not the
// MAS7012-DUP duplicate, and none of the other sample claims. Matching is EXACT (case-insensitive)
// on any of MAS7012's identifiers, so "208977012" can never accidentally match the dup "208977012D"
// (nor "df_208977012" match "df_208977012d"). One source of truth for every claim list in the app.
const VISIBLE_CLAIM_IDS = new Set<string>([
  'mas7012',        // new_claim_id
  '208977012',      // claim_number
  'df-208977012',   // claim_id (/api/claims)
  'df_208977012',   // playground scenario id
  // PRP10 encounter TEST claims (mock data in backend/agent/datafile1_claims.json), for testing the
  // encounter DLP / config v4.x. claim_number = new_claim_id = TEST-Ex, claim_id = DF-TEST-Ex.
  'test-e1', 'df-test-e1',
  'test-e2', 'df-test-e2',
  'test-e3', 'df-test-e3',
  'test-e4', 'df-test-e4',
  'test-e5', 'df-test-e5',
  'test-e7', 'df-test-e7',
  'test-e8', 'df-test-e8',
  // PRP10 test claims json 4 (config v5.0). claim_number = new_claim_id = PRP10-Xnn, claim_id = DF-PRP10-Xnn.
  ...Array.from({ length: 22 }, (_, i) => {
    const id = `prp10-x${String(i + 1).padStart(2, '0')}`;
    return [id, `df-${id}`];
  }).flat(),
]);

/** True if ANY of the supplied identifiers exactly matches the one visible claim (MAS7012). */
export function isVisibleClaim(...ids: Array<string | number | null | undefined>): boolean {
  return ids.some(id => id != null && VISIBLE_CLAIM_IDS.has(String(id).trim().toLowerCase()));
}
