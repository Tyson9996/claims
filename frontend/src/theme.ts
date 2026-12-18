// Claims Advisor design tokens
// Sample Health Plan brand: Plan blue primary + navy, Plan green accent,
// soft neutral surfaces, color-coded (functional) status states.

export const T = {
  // Brand — Sample Health Plan blue/green
  brand:        '#006BA6',   // Plan blue
  brandDeep:    '#003B71',   // Plan navy
  brandSoft:    '#E6F0F6',
  brandSofter:  '#F3F8FB',
  brandAccent:  '#6BA539',   // Plan green (secondary accent)
  brandAccentBg:'#EEF6E6',

  // Side-rail destination colors — Plan family (blue/navy/mid-blue/green/teal)
  railPink:     '#2E8BC0',   // mid blue
  railGreen:    '#6BA539',   // Plan green
  railOrange:   '#1A7A8A',   // Plan teal
  railPurple:   '#006BA6',   // Plan blue (was brand purple)

  // Surfaces
  bg:           '#FAF8FC',
  card:         '#ffffff',
  line:         '#E6E0EE',
  lineSoft:     '#F1ECF6',

  // Text
  ink:          '#1a1a1a',
  inkSoft:      '#3a3a40',
  muted:        '#5b6470',
  mutedSofter:  '#8b919b',

  // Status
  ok:           '#0f7b3a',
  okBg:         '#e6f4ec',
  warn:         '#b85c00',
  warnBg:       '#fff3e0',
  err:          '#b3261e',
  errBg:        '#fdecea',
  info:         '#0b5ed7',
  infoBg:       '#e7f0fb',

  // Decision shapes (flowchart) — pulled from screenshots
  decisionFill:  '#fff5b3',
  decisionStroke:'#dcb800',
  actionFill:    '#cfe2ff',
  actionStroke:  '#0b5ed7',
  startFill:     '#cfe2ff',
  endFill:       '#e6f4ec',
  noteFill:      '#E6F0F6',   // Plan light blue (was light purple)
  pathHighlight: '#b3261e',
};

export const REVIEW_COLOR = {
  accepted: { bg: T.okBg,   fg: T.ok   },
  edited:   { bg: T.warnBg, fg: T.warn },
  rejected: { bg: T.errBg,  fg: T.err  },
};

export const DISPOSITION_COLOR = {
  priced:     { bg: T.okBg,   fg: T.ok,    label: 'Priced'     },
  linked:     { bg: T.okBg,   fg: T.ok,    label: 'Linked'     },
  routed:     { bg: T.infoBg, fg: T.info,  label: 'Routed'     },
  overridden: { bg: T.warnBg, fg: T.warn,  label: 'Overridden' },
  denied:     { bg: T.errBg,  fg: T.err,   label: 'Denied'     },
  escalated:  { bg: T.infoBg, fg: T.info,  label: 'Escalated'  },
  unknown:    { bg: T.lineSoft, fg: T.muted, label: 'Unknown'  },
} as const;
export type Disposition = keyof typeof DISPOSITION_COLOR;
