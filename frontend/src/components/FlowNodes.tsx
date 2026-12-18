import { memo, useState } from 'react';
import { Handle, Position, NodeProps } from 'reactflow';
import { CheckCircle2, AlertCircle, XCircle, ArrowRightCircle, Workflow, CornerDownLeft, ExternalLink } from 'lucide-react';
import type { FlowNode } from '../types';

export interface NodeData {
  node: FlowNode;
  taken: boolean;
  notTaken: boolean;
  selected?: boolean;
  showNeedsWiring?: boolean;
}

const REVIEW_PILL: Record<string, { bg: string; fg: string; Icon: typeof CheckCircle2 }> = {
  pending:  { bg: '#eef0f3', fg: '#5b6470', Icon: AlertCircle  },
  accepted: { bg: '#e6f4ec', fg: '#0f7b3a', Icon: CheckCircle2 },
  edited:   { bg: '#fff3e0', fg: '#b85c00', Icon: AlertCircle  },
  rejected: { bg: '#fdecea', fg: '#b3261e', Icon: XCircle      },
};

// Mock-wired external input: a labeled placeholder to replace when the real system is wired in.
const WIRING_PILL = { bg: '#fff3e0', fg: '#b85c00', Icon: AlertCircle, label: 'needs wiring' };

function Tooltip({ node }: { node: FlowNode }) {
  return (
    <div style={{
      position: 'absolute',
      bottom: 'calc(100% + 8px)',
      left: '50%',
      transform: 'translateX(-50%)',
      background: '#1a1a1a',
      color: '#fff',
      padding: '10px 12px',
      borderRadius: 8,
      width: 240,
      fontSize: 11.5,
      fontWeight: 400,
      lineHeight: 1.45,
      pointerEvents: 'none',
      zIndex: 9999,
      boxShadow: '0 6px 20px rgba(0,0,0,0.25)',
    }}>
      <div style={{ fontWeight: 700, color: '#7FB2D4', marginBottom: 4, fontSize: 11, letterSpacing: 0.04 }}>
        {node.id}
      </div>
      {node.description && <div style={{ marginBottom: 6 }}>{node.description}</div>}
      {node.source?.section
        ? <div style={{ color: '#7FB2D4', fontSize: 11 }}>Source: {node.source.section}{node.source.page ? ` · p.${node.source.page}` : ''}</div>
        : node.rule_ref && <div style={{ color: '#9b9b9b', fontSize: 11 }}>Rule ref: {node.rule_ref}</div>}
    </div>
  );
}

function ReviewBadge({ node, showNeedsWiring = true }: { node: FlowNode; showNeedsWiring?: boolean }) {
  // A mock-wired external input takes precedence — it's the actionable "replace with the real
  // system" marker — but only when the "needs wiring" label toggle is on. Otherwise fall back to
  // the human review state. Guard against any unknown value so an unexpected review_state can
  // never blank the page.
  const wiring = !!node.needs_wiring && showNeedsWiring;
  const r = wiring
    ? WIRING_PILL
    : (node.review_state ? REVIEW_PILL[node.review_state] : undefined);
  if (!r) return null;
  const Icon = r.Icon;
  const label = wiring ? WIRING_PILL.label : node.review_state;
  return (
    <div style={{
      position: 'absolute', top: -8, right: -6, zIndex: 4,
      background: r.bg, color: r.fg, borderRadius: 999,
      padding: '2px 6px', display: 'flex', alignItems: 'center', gap: 3,
      fontSize: 11, fontWeight: 700, letterSpacing: 0.05,
      border: `1px solid ${r.fg}33`,
    }}>
      <Icon size={12} />
      {label}
    </div>
  );
}

// ---- Decision (SVG diamond) -------------------------------------------------

export const DecisionNode = memo(({ data }: NodeProps<NodeData>) => {
  const [hover, setHover] = useState(false);
  const n = data.node;
  const isSelected = !!data.selected;
  const stroke = data.taken ? '#b3261e' : (isSelected ? '#006BA6' : '#dcb800');
  const fill   = data.notTaken ? '#fffaeb' : (isSelected ? '#fffadb' : '#fff5b3');
  const opacity = data.notTaken ? 0.5 : 1;

  return (
    <div
      style={{ position: 'relative', width: 210, height: 135, opacity }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <svg viewBox="0 0 210 135" width="210" height="135" style={{ overflow: 'visible' }}>
        <polygon
          points="105,4 206,67 105,131 4,67"
          fill={fill}
          stroke={stroke}
          strokeWidth={data.taken || isSelected ? 2.8 : 1.6}
          style={{ filter: isSelected ? 'drop-shadow(0 0 6px rgba(0,107,166,0.55))' : 'none' }}
        />
      </svg>
      <div style={{
        position: 'absolute', inset: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        textAlign: 'center', padding: '22px 34px',
        fontSize: 12.5, fontWeight: 600, color: '#5e4400',
        pointerEvents: 'none', lineHeight: 1.25,
      }}>
        <span style={{ display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
          {n.label}
        </span>
      </div>
      <ReviewBadge node={n} showNeedsWiring={data.showNeedsWiring} />
      {hover && <Tooltip node={n} />}

      <Handle type="target" position={Position.Top}    id="t" style={{ background: '#dcb800', top: 3   }} />
      <Handle type="source" position={Position.Bottom} id="b" style={{ background: '#dcb800', bottom: 3 }} />
      <Handle type="source" position={Position.Right}  id="r" style={{ background: '#dcb800', right: 3 }} />
      <Handle type="source" position={Position.Left}   id="l" style={{ background: '#dcb800', left: 3  }} />
    </div>
  );
});

// ---- Sub-task call / return badges ----------------------------------------

function CallBadge({ node }: { node: FlowNode }) {
  if (node._calls) {
    return (
      <div style={{
        position: 'absolute', bottom: -9, left: '50%', transform: 'translateX(-50%)',
        background: '#ede9fe', color: '#6d28d9', borderRadius: 999,
        padding: '2px 7px', display: 'flex', alignItems: 'center', gap: 3,
        fontSize: 10, fontWeight: 700, letterSpacing: 0.04, whiteSpace: 'nowrap',
        border: '1px solid #c4b5fd', zIndex: 4,
      }}>
        <CornerDownLeft size={10} />
        sub task call
      </div>
    );
  }
  if (node.call_ref) {
    // Should not appear in assembled view — raw builder artifact surfaced as a warning
    return (
      <div style={{
        position: 'absolute', bottom: -9, left: '50%', transform: 'translateX(-50%)',
        background: '#fff7ed', color: '#c2410c', borderRadius: 999,
        padding: '2px 7px', display: 'flex', alignItems: 'center', gap: 3,
        fontSize: 10, fontWeight: 700, letterSpacing: 0.04, whiteSpace: 'nowrap',
        border: '1px solid #fed7aa', zIndex: 4,
      }}>
        <ExternalLink size={10} />
        unresolved call
      </div>
    );
  }
  if (node._task_return) {
    return (
      <div style={{
        position: 'absolute', bottom: -9, left: '50%', transform: 'translateX(-50%)',
        background: '#f0fdf4', color: '#15803d', borderRadius: 999,
        padding: '2px 7px', display: 'flex', alignItems: 'center', gap: 3,
        fontSize: 10, fontWeight: 700, letterSpacing: 0.04, whiteSpace: 'nowrap',
        border: '1px solid #86efac', zIndex: 4,
      }}>
        <CornerDownLeft size={10} style={{ transform: 'scaleX(-1)' }} />
        returns
      </div>
    );
  }
  return null;
}

// ---- Action (rounded rectangle) --------------------------------------------

export const ActionNode = memo(({ data }: NodeProps<NodeData>) => {
  const [hover, setHover] = useState(false);
  const n = data.node;
  const opacity = data.notTaken ? 0.5 : 1;
  const taken = data.taken;
  const isSelected = !!data.selected;
  const hasCall   = !!(n._calls || n.call_ref);
  const isReturn  = !!n._task_return;
  const borderColor = taken ? '#b3261e'
    : isSelected ? '#006BA6'
    : hasCall     ? '#6d28d9'
    : isReturn    ? '#15803d'
    : '#0b5ed7';
  const bg = taken ? '#dbe8ff'
    : isSelected ? '#E6F0F6'
    : hasCall    ? '#f5f3ff'
    : isReturn   ? '#f0fdf4'
    : '#cfe2ff';
  const hasBadge = hasCall || isReturn;
  return (
    <div
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'relative',
        background: bg,
        border: `${taken || isSelected ? 2.6 : 1.6}px solid ${borderColor}`,
        borderRadius: 8,
        padding: '12px 16px',
        paddingBottom: hasBadge ? '20px' : '12px',
        minWidth: 160, maxWidth: 230,
        fontSize: 13, fontWeight: 600,
        color: hasCall ? '#4c1d95' : isReturn ? '#14532d' : '#1a3a76',
        textAlign: 'center',
        lineHeight: 1.3,
        opacity,
        boxShadow: isSelected ? '0 0 12px rgba(0,107,166,0.45)' : '0 1px 2px rgba(0,0,0,0.05)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6 }}>
        {hasCall ? <CornerDownLeft size={13} style={{ flexShrink: 0 }} /> : <ArrowRightCircle size={13} style={{ flexShrink: 0 }} />}
        <span style={{ display: '-webkit-box', WebkitLineClamp: 3, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{n.label}</span>
      </div>
      <ReviewBadge node={n} showNeedsWiring={data.showNeedsWiring} />
      <CallBadge node={n} />
      {hover && <Tooltip node={n} />}
      <Handle type="target" position={Position.Top}    id="t" style={{ background: borderColor }} />
      <Handle type="source" position={Position.Bottom} id="b" style={{ background: borderColor }} />
      <Handle type="source" position={Position.Right}  id="r" style={{ background: borderColor }} />
      <Handle type="source" position={Position.Left}   id="l" style={{ background: borderColor }} />
    </div>
  );
});

// ---- Start (pill) -----------------------------------------------------------

export const StartNode = memo(({ data }: NodeProps<NodeData>) => {
  const n = data.node;
  return (
    <div style={{
      background: 'linear-gradient(180deg, #f4f1fa, #E6F0F6)',
      border: '1.6px solid #003B71',
      borderRadius: 999,
      padding: '10px 18px',
      fontSize: 12, fontWeight: 700,
      color: '#003B71',
      letterSpacing: 0.04,
      textTransform: 'uppercase',
      display: 'flex', alignItems: 'center', gap: 6,
    }}>
      <Handle type="target" id="t" position={Position.Top} style={{ background: '#003B71' }} />
      <Workflow size={12} /> {n.label}
      <Handle type="source" id="b" position={Position.Bottom} style={{ background: '#003B71' }} />
    </div>
  );
});

// ---- End (badge) ------------------------------------------------------------

const END_COLOR_BY_KIND: Record<string, { bg: string; fg: string }> = {
  deny:    { bg: '#fdecea', fg: '#b3261e' },
  accept:  { bg: '#e6f4ec', fg: '#0f7b3a' },
  pay:     { bg: '#e6f4ec', fg: '#0f7b3a' },
  route:   { bg: '#e7f0fb', fg: '#0b5ed7' },
  handoff: { bg: '#f3e8ff', fg: '#7c3aed' },
};
const END_COLOR_BY_LABEL: Record<string, { bg: string; fg: string }> = {
  Linked:     { bg: '#e6f4ec', fg: '#0f7b3a' },
  Routed:     { bg: '#e7f0fb', fg: '#0b5ed7' },
  Overridden: { bg: '#fff3e0', fg: '#b85c00' },
  Denied:     { bg: '#fdecea', fg: '#b3261e' },
};

export const EndNode = memo(({ data }: NodeProps<NodeData>) => {
  const n = data.node;
  const c = (n.end_kind ? END_COLOR_BY_KIND[n.end_kind] : undefined)
    ?? END_COLOR_BY_LABEL[n.label]
    ?? { bg: '#e6f4ec', fg: '#0f7b3a' };
  const taken = data.taken;
  const opacity = data.notTaken ? 0.45 : 1;
  return (
    <div style={{
      background: c.bg,
      border: `${taken ? 2.5 : 1.6}px solid ${taken ? '#b3261e' : c.fg}`,
      borderRadius: 999,
      padding: '8px 16px',
      fontSize: 12, fontWeight: 700,
      color: c.fg,
      letterSpacing: 0.04, textTransform: 'uppercase',
      display: 'flex', alignItems: 'center', gap: 6,
      opacity,
    }}>
      {n.end_kind === 'handoff' ? <ExternalLink size={12} /> : <CheckCircle2 size={12} />}
      {n.label}
      <Handle type="target" position={Position.Top} style={{ background: c.fg }} />
    </div>
  );
});

export const NODE_TYPES = {
  decision: DecisionNode,
  action:   ActionNode,
  start:    StartNode,
  end:      EndNode,
};
