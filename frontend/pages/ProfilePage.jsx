// ============================================================
// MODULE: Profile & Resume Page
// ============================================================
// PURPOSE:
// Provides the single-active-PDF resume management interface,
// allowing users to upload, inspect, replace, or remove the
// PDF resume attached to outreach campaigns.
//
// RESPONSIBILITIES:
// - Display empty-state PDF upload dropzone when no resume exists
// - Display active resume filename, formatted byte size, and upload date
// - Trigger parent upload/replace and removal callbacks with loading locks
// ============================================================

// SECTION 01: Imports

import React from 'react';
import { Check, FileText, Trash2, Upload } from 'lucide-react';

// SECTION 02: Component Definition

/**
 * Resume upload and management page.
 *
 * @param {object} props
 * @param {{name: string, size?: string, uploadedAt?: string|null}|null} props.resume
 * @param {boolean} props.resumeLoading
 * @param {(event: React.ChangeEvent<HTMLInputElement>) => void} props.onResumeUpload
 * @param {() => void} props.onResumeRemove
 * @returns {JSX.Element}
 */
export function ProfilePage({ resume, resumeLoading, onResumeUpload, onResumeRemove }) {
  const uploadedDateLabel = resume?.uploadedAt
    ? new Date(resume.uploadedAt).toLocaleDateString()
    : '';

  return (
    <div className="flex-1 overflow-y-auto p-8">
      <div className="max-w-4xl mx-auto">
        <h1 className="text-3xl font-normal text-gray-900 mb-8">Profile & Resume</h1>

        {/* Resume Upload Section */}
        <div className="bg-white border border-gray-200 rounded-lg p-6 mb-6">
          <h2 className="text-xl font-medium text-gray-900 mb-4">Resume</h2>

          {!resume ? (
            <div className="border-2 border-dashed border-gray-300 rounded-lg p-8 text-center">
              <Upload className="w-12 h-12 text-gray-400 mx-auto mb-4" />
              <p className="text-gray-600 mb-4">Upload your resume (PDF only)</p>
              {resumeLoading ? (
                <p className="text-blue-600">Uploading resume...</p>
              ) : (
                <label className="inline-block">
                  <input
                    type="file"
                    accept=".pdf,application/pdf"
                    onChange={onResumeUpload}
                    className="hidden"
                    disabled={resumeLoading}
                  />
                  <span className="bg-blue-600 hover:bg-blue-700 text-white px-6 py-2 rounded cursor-pointer inline-block">
                    Choose File
                  </span>
                </label>
              )}
            </div>
          ) : (
            <div className="border border-gray-200 rounded-lg p-4">
              <div className="flex items-center justify-between mb-4">
                <div className="flex items-center gap-3">
                  <FileText className="w-8 h-8 text-red-600" />
                  <div>
                    <p className="font-medium text-gray-900">{resume.name}</p>
                    <p className="text-sm text-gray-500">
                      {resume.size}
                      {uploadedDateLabel ? ` • Uploaded ${uploadedDateLabel}` : ''}
                    </p>
                  </div>
                </div>
                <div className="flex gap-2">
                  <label className="p-2 hover:bg-blue-50 text-blue-600 rounded flex items-center gap-2 cursor-pointer">
                    <input
                      type="file"
                      accept=".pdf,application/pdf"
                      onChange={onResumeUpload}
                      className="hidden"
                      disabled={resumeLoading}
                    />
                    <Upload className="w-4 h-4" />
                    {resumeLoading ? 'Uploading...' : 'Replace'}
                  </label>
                  <button
                    onClick={onResumeRemove}
                    disabled={resumeLoading}
                    className="p-2 hover:bg-red-50 text-red-600 rounded flex items-center gap-2 disabled:opacity-50"
                  >
                    <Trash2 className="w-4 h-4" />
                    Remove
                  </button>
                </div>
              </div>

              <div className="bg-green-50 border border-green-200 rounded p-4 text-sm text-green-800 flex items-start gap-3">
                <div className="bg-green-100 p-1 rounded-full mt-0.5">
                  <Check className="w-4 h-4 text-green-600" />
                </div>
                <div>
                  <p className="font-semibold">Ready to Attach</p>
                  <p>
                    This resume will be attached when &quot;Attach Resume as PDF&quot; is enabled on
                    a campaign.
                  </p>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default ProfilePage;
