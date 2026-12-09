// ============================================================
// MODULE: Email Template Editor Page
// ============================================================
// PURPOSE:
// Provides the Jinja2 outreach email template editor backed by
// GET /api/template and POST /api/template.
//
// RESPONSIBILITIES:
// - Fetch the active email_template.txt content on mount
// - Display supported Jinja2 personalization placeholders
// - Persist edited template text and surface backend syntax or
//   sandbox validation error messages
// ============================================================

// SECTION 01: Imports

import React, { useEffect, useState } from 'react';

import { apiRequest } from '../services/api.js';

// SECTION 02: Component Definition, State, and Effects

/**
 * Jinja2 email template editor page.
 *
 * @returns {JSX.Element}
 */
export function TemplatePage() {
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    loadTemplate();
  }, []);

  // SECTION 03: API Handlers

  /**
   * Load the current template content from GET /api/template.
   */
  const loadTemplate = async () => {
    try {
      const data = await apiRequest('/template');
      if (data && typeof data.content === 'string') {
        setContent(data.content);
      }
    } catch (error) {
      console.error('Error loading template:', error);
    } finally {
      setLoading(false);
    }
  };

  /**
   * Save updated template content via POST /api/template, displaying
   * backend line-number syntax or trial-render errors if rejected.
   */
  const handleSave = async () => {
    setSaving(true);
    try {
      await apiRequest('/template', {
        method: 'POST',
        body: { content },
      });
      alert('Template saved successfully!');
    } catch (error) {
      console.error('Error saving template:', error);
      alert(error.status ? `Failed to save template: ${error.message}` : 'Error saving template');
    } finally {
      setSaving(false);
    }
  };

  // SECTION 04: UI Rendering

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <div className="flex items-center justify-between mb-8">
          <h1 className="text-3xl font-normal text-gray-900">Email Template</h1>
          <button
            onClick={handleSave}
            disabled={saving}
            className="bg-blue-600 hover:bg-blue-700 text-white px-6 py-2 rounded font-medium disabled:opacity-50 flex items-center gap-2"
          >
            {saving ? 'Saving...' : 'Save Template'}
          </button>
        </div>

        <div className="bg-white border border-gray-200 rounded-lg p-6">
          <div className="mb-4 bg-blue-50 border border-blue-200 rounded p-4 text-sm text-blue-800">
            <p className="font-semibold mb-2">Template Variables</p>
            <p>You can use Jinja2 syntax for variables:</p>
            <ul className="list-disc list-inside mt-2 space-y-1">
              <li>
                <code>{`{{ company_name }}`}</code> - Recipient&apos;s company
              </li>
              <li>
                <code>{`{{ position }}`}</code> - Recipient&apos;s position
              </li>
              <li>
                <code>{`{{ industry }}`}</code> - Company industry
              </li>
              <li>
                <code>{`{{ location }}`}</code> - Company location
              </li>
            </ul>
            <p className="mt-3">
              The first line of the template starting with &quot;Subject:&quot; will be used as the
              email subject.
            </p>
          </div>

          {loading ? (
            <div className="text-center py-12 text-gray-500">Loading template...</div>
          ) : (
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              className="w-full h-[600px] border border-gray-300 rounded-lg p-4 font-mono text-sm leading-relaxed outline-none focus:ring-2 focus:ring-blue-500"
              placeholder="Subject: Your Subject Here&#10;&#10;Hi There,&#10;&#10;Body of the email..."
            />
          )}
        </div>
      </div>
    </div>
  );
}

export default TemplatePage;
