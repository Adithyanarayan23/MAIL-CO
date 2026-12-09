// ============================================================
// MODULE: Status Badge Component
// ============================================================
// PURPOSE:
// Renders a rounded pill badge displaying campaign or recipient
// delivery status labels with pre-resolved Tailwind color classes.
//
// RESPONSIBILITIES:
// - Render compact ('sm') recipient badges and standard ('md')
//   campaign badges while preserving exact pill styling
// ============================================================

// SECTION 01: Imports

import React from 'react';

// SECTION 02: Component Definition

/**
 * Reusable pill badge for campaign and recipient statuses.
 *
 * @param {object} props
 * @param {string} props.label - Human-readable status text.
 * @param {string} props.badgeClass - Tailwind background/text color classes.
 * @param {'md'|'sm'} [props.size='md'] - 'md' for campaign headers/cards, 'sm' for recipient rows.
 * @param {string} [props.className=''] - Optional extra utility classes (e.g. 'flex-shrink-0').
 * @returns {JSX.Element}
 */
export function StatusBadge({ label, badgeClass, size = 'md', className = '' }) {
  const sizeClass = size === 'sm' ? 'px-2.5 py-0.5 text-xs' : 'px-3 py-1 text-sm';
  const extra = className ? ` ${className}` : '';
  return (
    <span className={`${sizeClass} rounded-full font-medium${extra} ${badgeClass}`}>{label}</span>
  );
}

export default StatusBadge;
