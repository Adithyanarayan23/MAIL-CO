// ============================================================
// MODULE: MAIL-CO Transitional Root Frontend Coordinator
// ============================================================
// PURPOSE:
// Coordinates top-level application state, navigation, passive
// campaign polling, sidebar layout, and the floating compose
// modal while delegating page views to frontend/pages/*.
//
// TRANSITIONAL NOTE (Subphase C):
// - Services, constants, and utilities live in frontend/{services,constants,utils}/
// - Page components live in frontend/pages/
// - Shared UI components (Sidebar, ComposeModal, StatusBadge, CampaignCard,
//   CampaignStatsGrid, CampaignNoticeBanner, InboxToolbar, EmailListView)
//   live in frontend/components/
// - Custom hooks (Subphase D) and entry-point migration to frontend/App.jsx
//   (Subphase E) are scheduled for subsequent subphases.
// ============================================================

// SECTION 01: Imports and Transitional Re-Exports

import React, { useEffect, useState } from 'react';

import { ComposeModal } from './frontend/components/emails/ComposeModal.jsx';
import { Sidebar } from './frontend/components/layout/Sidebar.jsx';
import { MAIL_FOLDER_DEFINITIONS, MENU_ITEMS } from './frontend/constants/navigation.js';
import { AnalyticsPage } from './frontend/pages/AnalyticsPage.jsx';
import { CampaignCreationPage } from './frontend/pages/CampaignCreationPage.jsx';
import {
  CampaignDetailPage,
  CampaignDetailView,
} from './frontend/pages/CampaignDetailPage.jsx';
import { CampaignsPage } from './frontend/pages/CampaignsPage.jsx';
import { EmailViewPage } from './frontend/pages/EmailViewPage.jsx';
import { InboxPage } from './frontend/pages/InboxPage.jsx';
import { ProfilePage } from './frontend/pages/ProfilePage.jsx';
import { TemplatePage } from './frontend/pages/TemplatePage.jsx';
import { apiRequest } from './frontend/services/api.js';
import {
  createCampaignRefreshController,
  executeCancelCampaignAction,
} from './frontend/services/campaignRefresh.js';
import {
  buildCampaignSnapshotMap,
  getCampaignStatusMeta,
  getRecipientDeliveryMeta,
  shouldRefreshEmailsOnCampaignUpdate,
} from './frontend/utils/campaignStatus.js';
import {
  detectUserTimezone,
  formatCampaignSchedule,
  getAvailableTimezones,
  getDefaultScheduleInputs,
  isValidTimezoneId,
  normalizeTimezoneId,
  resolveScheduledDateTime,
} from './frontend/utils/dateTime.js';
import {
  filterEmailsByFolderAndQuery,
  matchesEmailIdentifier,
} from './frontend/utils/emailHelpers.js';

export {
  AnalyticsPage,
  buildCampaignSnapshotMap,
  CampaignCreationPage,
  CampaignDetailPage,
  CampaignDetailView,
  CampaignsPage,
  createCampaignRefreshController,
  detectUserTimezone,
  EmailViewPage,
  executeCancelCampaignAction,
  formatCampaignSchedule,
  getAvailableTimezones,
  getCampaignStatusMeta,
  getDefaultScheduleInputs,
  getRecipientDeliveryMeta,
  InboxPage,
  isValidTimezoneId,
  normalizeTimezoneId,
  ProfilePage,
  resolveScheduledDateTime,
  shouldRefreshEmailsOnCampaignUpdate,
  TemplatePage,
};

// SECTION 02: Root Application Component and State

export default function MailCo() {
  const [currentPage, setCurrentPage] = useState('inbox');
  const [activeFolder, setActiveFolder] = useState('inbox');
  const [selectedEmail, setSelectedEmail] = useState(null);
  const [emails, setEmails] = useState([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [isComposeOpen, setIsComposeOpen] = useState(false);
  const [composeMinimized, setComposeMinimized] = useState(false);

  // Resume state
  const [resume, setResume] = useState(null);
  const [resumeLoading, setResumeLoading] = useState(false);

  // Campaign state
  const [campaigns, setCampaigns] = useState([]);
  const [selectedCampaign, setSelectedCampaign] = useState(null);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignAction, setCampaignAction] = useState({ id: null, type: null });
  const [campaignNotice, setCampaignNotice] = useState(null);
  const isMountedRef = React.useRef(true);
  const prevCampaignSnapRef = React.useRef(null);
  const suppressNextAutoEmailSyncRef = React.useRef(false);
  const campaignRefreshControllerRef = React.useRef(null);

  // Gmail state
  const [gmailConnected, setGmailConnected] = useState(false);
  const [gmailEmail, setGmailEmail] = useState('');
  const [syncing, setSyncing] = useState(false);

  // Compose state
  const [composeTo, setComposeTo] = useState('');
  const [composeSubject, setComposeSubject] = useState('');
  const [composeBody, setComposeBody] = useState('');
  const [composeAttachments, setComposeAttachments] = useState([]);
  const [sending, setSending] = useState(false);
  const fileInputRef = React.useRef(null);

  // SECTION 03: Navigation Metadata and Lifecycle Effects

  const handleAttachmentClick = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = (e) => {
    if (e.target.files && e.target.files.length > 0) {
      setComposeAttachments([...composeAttachments, ...Array.from(e.target.files)]);
    }
  };

  const removeAttachment = (index) => {
    setComposeAttachments(composeAttachments.filter((_, i) => i !== index));
  };

  const folders = MAIL_FOLDER_DEFINITIONS.map((folderDef) => ({
    ...folderDef,
    count:
      folderDef.id === 'starred'
        ? emails.filter((e) => e.starred).length
        : emails.filter((e) => e.folder === folderDef.id).length,
  }));

  const menuItems = MENU_ITEMS;

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  // Load resume, campaigns, Gmail status, and emails on mount
  useEffect(() => {
    loadResume();
    loadCampaigns();
    checkGmailStatus();
    loadEmails();
  }, []);

  // SECTION 04: Resume and Campaign Refresh Coordination

  const loadResume = async () => {
    try {
      const data = await apiRequest('/resume');
      if (data) {
        setResume({
          name: data.filename || data.name,
          size: data.size || '',
          uploadedAt: data.uploadedAt || null,
        });
      }
    } catch (error) {
      if (error.status === 404) {
        // Resume might not exist yet, that's okay
        setResume(null);
        console.log('No resume found');
      } else if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading resume:', error);
      }
    }
  };

  if (!campaignRefreshControllerRef.current) {
    campaignRefreshControllerRef.current = createCampaignRefreshController({
      fetchCampaigns: () => apiRequest('/campaigns'),
      onApply: (data) => {
        const shouldSyncSent =
          !suppressNextAutoEmailSyncRef.current &&
          shouldRefreshEmailsOnCampaignUpdate(prevCampaignSnapRef.current, data);
        suppressNextAutoEmailSyncRef.current = false;
        prevCampaignSnapRef.current = buildCampaignSnapshotMap(data);

        setCampaigns(data);
        setSelectedCampaign((prev) => {
          if (!prev) return null;
          const updated = data.find((c) => c.id === prev.id);
          return updated || null;
        });

        if (shouldSyncSent) {
          loadEmails();
        }
      },
      onLoadingChange: (isLoading) => {
        setCampaignsLoading(isLoading);
      },
      onError: (error) => {
        console.error('Error loading campaigns:', error);
        // Don't show alert for network errors - backend might not be running
        if (error && error.message && error.message.includes('Failed to fetch')) {
          console.warn(
            'Backend server might not be running. Make sure Flask server is running on port 5001'
          );
        }
      },
      isMounted: () => isMountedRef.current,
    });
  }

  const invalidateCampaignRefresh = () => {
    campaignRefreshControllerRef.current?.invalidate();
  };

  const loadCampaigns = async ({
    silent = false,
    force = false,
    suppressEmailSync = false,
  } = {}) => {
    if (suppressEmailSync) {
      suppressNextAutoEmailSyncRef.current = true;
    }
    return campaignRefreshControllerRef.current.refresh({ silent, force });
  };

  const hasLiveScheduledOrSending = campaigns.some(
    (c) => c && (c.status === 'scheduled' || c.status === 'sending')
  );

  // Passive read-only status refresh when viewing active scheduled/sending campaigns (never triggers sending)
  useEffect(() => {
    if (currentPage !== 'campaigns' || !hasLiveScheduledOrSending) {
      return undefined;
    }
    const intervalId = setInterval(() => {
      loadCampaigns({ silent: true });
    }, 5000);
    return () => clearInterval(intervalId);
  }, [currentPage, hasLiveScheduledOrSending]);

  // SECTION 05: Resume and Campaign Action Handlers

  const handleResumeUpload = async (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }

    const hasPdfExtension = Boolean(file.name && file.name.toLowerCase().endsWith('.pdf'));
    const normalizedMime = (file.type || '').toLowerCase();
    const allowedMimeTypes = [
      'application/pdf',
      'application/x-pdf',
      'application/octet-stream',
      '',
    ];

    if (!hasPdfExtension || !allowedMimeTypes.includes(normalizedMime)) {
      alert('Invalid file type. Please upload a PDF file (.pdf).');
      event.target.value = '';
      return;
    }

    setResumeLoading(true);
    const formData = new FormData();
    formData.append('file', file);

    try {
      const data = await apiRequest('/resume/upload', {
        method: 'POST',
        body: formData,
      });

      setResume({
        name: data.filename || data.name,
        size: data.size || '',
        uploadedAt: data.uploadedAt || null,
      });
    } catch (error) {
      console.error('Error uploading resume:', error);
      alert(error.status ? `Error: ${error.message}` : 'Failed to upload resume');
    } finally {
      setResumeLoading(false);
      event.target.value = '';
    }
  };

  const handleResumeRemove = async () => {
    if (!resume) return;

    try {
      await apiRequest(`/resume/${encodeURIComponent(resume.name)}`, {
        method: 'DELETE',
      });

      setResume(null);
    } catch (error) {
      console.error('Error removing resume:', error);
      alert(
        error.status ? `Failed to remove resume: ${error.message}` : 'Failed to remove resume'
      );
    }
  };

  // Campaign creation (Draft, Immediate Send Now, or Scheduled)
  const handleCreateCampaign = async (campaignData) => {
    if (campaignAction.type) {
      return;
    }

    const sendImmediately = Boolean(campaignData.sendImmediately);
    const isScheduled = Boolean(campaignData.scheduledAt);

    if (sendImmediately) {
      const recipientCount = Array.isArray(campaignData.recipients)
        ? campaignData.recipients.length
        : 0;
      if (
        !confirm(
          `Are you sure you want to send "${campaignData.name}" immediately to ${recipientCount} recipient(s)?`
        )
      ) {
        return;
      }
    }

    setCampaignAction({ id: 'new', type: 'creating' });
    setCampaignNotice(null);

    try {
      const requestBody = {
        name: campaignData.name,
        recipients: campaignData.recipients,
        attachResume: campaignData.attachResume,
      };
      if (isScheduled) {
        requestBody.scheduledAt = campaignData.scheduledAt;
        requestBody.scheduledTimezone = campaignData.scheduledTimezone;
      }

      const created = await apiRequest('/campaigns', {
        method: 'POST',
        body: requestBody,
      });

      invalidateCampaignRefresh();
      setSelectedCampaign(null);
      setCurrentPage('campaigns');

      if (sendImmediately && created && created.id !== undefined) {
        setCampaignAction({ id: created.id, type: 'sending' });
        try {
          const sendResult = await apiRequest(`/campaigns/${created.id}/send`, {
            method: 'POST',
          });
          invalidateCampaignRefresh();
          setCampaignNotice({
            type: sendResult.partialFailure ? 'info' : 'success',
            message: `Campaign "${created.name}" sent: ${sendResult.sent} sent, ${sendResult.failed} failed.`,
          });
        } catch (sendError) {
          invalidateCampaignRefresh();
          console.error('Error sending newly created campaign:', sendError);
          setCampaignNotice({
            type: 'error',
            message: sendError.status
              ? `Campaign created as draft, but sending failed: ${sendError.message}`
              : 'Campaign created, but failed to send emails.',
          });
        } finally {
          await loadCampaigns({ force: true, suppressEmailSync: true });
          await loadEmails();
        }
        return;
      }

      if (isScheduled && created) {
        const info = formatCampaignSchedule(created.scheduledAt, created.scheduledTimezone);
        setCampaignNotice({
          type: 'success',
          message: info
            ? `Campaign "${created.name}" scheduled for ${info.dateLabel} at ${info.timeLabel} (${info.timezoneLabel}).`
            : `Campaign "${created.name}" scheduled successfully.`,
        });
      } else if (created) {
        setCampaignNotice({
          type: 'success',
          message: `Draft campaign "${created.name}" created.`,
        });
      }

      await loadCampaigns({ force: true });
    } catch (error) {
      console.error('Error creating campaign:', error);
      throw error;
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  const handleSendCampaign = async (campaignId) => {
    if (campaignAction.type) {
      return;
    }
    if (
      !confirm(
        'Are you sure you want to send this campaign? This will send emails to all recipients.'
      )
    ) {
      return;
    }

    setCampaignAction({ id: campaignId, type: 'sending' });
    setCampaignNotice(null);
    try {
      const result = await apiRequest(`/campaigns/${campaignId}/send`, {
        method: 'POST',
      });

      invalidateCampaignRefresh();
      setCampaignNotice({
        type: result.partialFailure ? 'info' : 'success',
        message: `Campaign sent! ${result.sent} emails sent, ${result.failed} failed.`,
      });
      await loadCampaigns({ force: true, suppressEmailSync: true });
      await loadEmails();
    } catch (error) {
      invalidateCampaignRefresh();
      console.error('Error sending campaign:', error);
      const errText = error.status ? `Error: ${error.message}` : 'Failed to send campaign';
      setCampaignNotice({ type: 'error', message: errText });
      await loadCampaigns({ silent: true, force: true });
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  const handleCancelCampaign = async (campaign) => {
    return executeCancelCampaignAction({
      campaign,
      currentActionType: campaignAction.type,
      confirmFn: (msg) => confirm(msg),
      requestFn: apiRequest,
      invalidateRefresh: invalidateCampaignRefresh,
      applyCampaignUpdate: (updatedCampaign) => {
        setCampaigns((prev) =>
          prev.map((c) => (c.id === updatedCampaign.id ? updatedCampaign : c))
        );
        setSelectedCampaign((prev) =>
          prev && prev.id === updatedCampaign.id ? updatedCampaign : prev
        );
      },
      setAction: setCampaignAction,
      setNotice: setCampaignNotice,
      refreshCampaigns: loadCampaigns,
    });
  };

  const handleDeleteCampaign = async (campaign) => {
    if (!campaign || campaign.id === undefined || campaignAction.type) {
      return;
    }
    if (!confirm(`Delete campaign "${campaign.name}"? This action cannot be undone.`)) {
      return;
    }

    setCampaignAction({ id: campaign.id, type: 'deleting' });
    setCampaignNotice(null);

    try {
      await apiRequest(`/campaigns/${campaign.id}`, {
        method: 'DELETE',
      });
      invalidateCampaignRefresh();
      setSelectedCampaign((prev) => (prev && prev.id === campaign.id ? null : prev));
      setCampaignNotice({
        type: 'success',
        message: `Campaign "${campaign.name}" deleted.`,
      });
      await loadCampaigns({ silent: true, force: true });
    } catch (error) {
      invalidateCampaignRefresh();
      console.error('Error deleting campaign:', error);
      setCampaignNotice({
        type: 'error',
        message: error.message || 'Failed to delete campaign.',
      });
      await loadCampaigns({ silent: true, force: true });
    } finally {
      setCampaignAction({ id: null, type: null });
    }
  };

  // SECTION 06: Gmail, Mailbox, and Compose Handlers

  const checkGmailStatus = async () => {
    try {
      const data = await apiRequest('/gmail/status');
      if (data) {
        setGmailConnected(data.connected);
        setGmailEmail(data.email || '');
      }
    } catch (error) {
      // Don't show error for network issues - backend might not be running
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error checking Gmail status:', error);
      }
    }
  };

  const connectGmail = async () => {
    try {
      const data = await apiRequest('/gmail/auth');
      if (data && data.auth_url) {
        window.location.href = data.auth_url;
      } else {
        alert('Error: No authorization URL received');
      }
    } catch (error) {
      if (error.status) {
        console.error('Gmail auth error:', error.data || error);
        alert(
          `Error: ${
            error.message ||
            'Failed to connect Gmail. Please check if client_secret.json file exists in the project root.'
          }`
        );
      } else {
        console.error('Error connecting Gmail:', error);
        alert(
          `Failed to connect Gmail: ${error.message}\n\nMake sure:\n1. client_secret.json file exists in project root\n2. Backend server is running\n3. Check browser console for details`
        );
      }
    }
  };

  const syncEmails = async () => {
    setSyncing(true);
    try {
      const data = await apiRequest('/emails/sync', {
        method: 'POST',
      });
      alert(`Synced ${data.synced} emails (${data.inbox} inbox, ${data.sent} sent)`);
      await loadEmails();
    } catch (error) {
      console.error('Error syncing emails:', error);
      alert(error.status ? `Error: ${error.message}` : 'Failed to sync emails');
    } finally {
      setSyncing(false);
    }
  };

  const loadEmails = async () => {
    try {
      const data = await apiRequest('/emails?folder=all');
      if (Array.isArray(data)) {
        setEmails(data);
      }
    } catch (error) {
      // Don't show error for network issues - backend might not be running
      if (!error.message.includes('Failed to fetch')) {
        console.error('Error loading emails:', error);
      }
    }
  };

  const toggleStar = async (emailId, e) => {
    if (e) e.stopPropagation();
    if (emailId === undefined || emailId === null) return;

    try {
      const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/star`, {
        method: 'POST',
      });
      if (data && typeof data.starred === 'boolean') {
        setEmails((prevEmails) =>
          prevEmails.map((email) =>
            matchesEmailIdentifier(email, emailId) ? { ...email, starred: data.starred } : email
          )
        );
        setSelectedEmail((prevSelected) =>
          matchesEmailIdentifier(prevSelected, emailId)
            ? { ...prevSelected, starred: data.starred }
            : prevSelected
        );
      }
    } catch (error) {
      console.error('Error toggling star:', error);
    }
  };

  const toggleRead = async (emailId, explicitRead) => {
    if (emailId === undefined || emailId === null) return;

    const currentItem =
      emails.find((email) => matchesEmailIdentifier(email, emailId)) ||
      (matchesEmailIdentifier(selectedEmail, emailId) ? selectedEmail : null);
    const previousRead = currentItem ? Boolean(currentItem.read) : false;
    const nextRead = typeof explicitRead === 'boolean' ? explicitRead : !previousRead;

    setEmails((prevEmails) =>
      prevEmails.map((email) =>
        matchesEmailIdentifier(email, emailId) ? { ...email, read: nextRead } : email
      )
    );
    setSelectedEmail((prevSelected) =>
      matchesEmailIdentifier(prevSelected, emailId)
        ? { ...prevSelected, read: nextRead }
        : prevSelected
    );

    try {
      const data = await apiRequest(`/emails/${encodeURIComponent(emailId)}/read`, {
        method: 'POST',
        body: typeof explicitRead === 'boolean' ? { read: explicitRead } : {},
      });
      if (data && typeof data.read === 'boolean') {
        setEmails((prevEmails) =>
          prevEmails.map((email) =>
            matchesEmailIdentifier(email, emailId) ? { ...email, read: data.read } : email
          )
        );
        setSelectedEmail((prevSelected) =>
          matchesEmailIdentifier(prevSelected, emailId)
            ? { ...prevSelected, read: data.read }
            : prevSelected
        );
      }
    } catch (error) {
      console.error('Error updating read status:', error);
      setEmails((prevEmails) =>
        prevEmails.map((email) =>
          matchesEmailIdentifier(email, emailId) ? { ...email, read: previousRead } : email
        )
      );
      setSelectedEmail((prevSelected) =>
        matchesEmailIdentifier(prevSelected, emailId)
          ? { ...prevSelected, read: previousRead }
          : prevSelected
      );
    }
  };

  const handleEmailClick = (email) => {
    const emailKey = email.id ?? email.gmail_id;
    setSelectedEmail({ ...email, read: true });
    if (!email.read) {
      toggleRead(emailKey, true);
    }
  };

  const handleSendEmail = async () => {
    if (!composeTo || !composeSubject || !composeBody) {
      alert('Please fill in all fields');
      return;
    }

    setSending(true);
    const formData = new FormData();
    formData.append('to', composeTo);
    formData.append('subject', composeSubject);
    formData.append('body', composeBody);

    composeAttachments.forEach((file) => {
      formData.append('files', file);
    });

    try {
      await apiRequest('/email/send', {
        method: 'POST',
        body: formData,
      });

      alert('Email sent successfully!');
      setIsComposeOpen(false);
      setComposeTo('');
      setComposeSubject('');
      setComposeBody('');
      setComposeAttachments([]);
      loadEmails(); // Refresh sent folder
    } catch (error) {
      console.error('Error sending email:', error);
      alert(
        error.status ? `Failed to send: ${error.message}` : 'Error sending email. Check console.'
      );
    } finally {
      setSending(false);
    }
  };

  const handleBack = () => {
    setSelectedEmail(null);
  };

  const filteredEmails = filterEmailsByFolderAndQuery(emails, activeFolder, searchQuery);

  // SECTION 07: Page Routing and Shell Layout Rendering

  const renderPage = () => {
    if (currentPage === 'profile') {
      return (
        <ProfilePage
          resume={resume}
          resumeLoading={resumeLoading}
          onResumeUpload={handleResumeUpload}
          onResumeRemove={handleResumeRemove}
        />
      );
    }
    if (currentPage === 'create-campaign') {
      return (
        <CampaignCreationPage
          onCreateCampaign={handleCreateCampaign}
          onCancel={() => setCurrentPage('campaigns')}
          resume={resume}
          isSubmitting={campaignAction.type === 'creating' || campaignAction.type === 'sending'}
        />
      );
    }
    if (currentPage === 'campaigns') {
      const activeSelectedCampaign = selectedCampaign
        ? campaigns.find((c) => c.id === selectedCampaign.id) || selectedCampaign
        : null;

      if (activeSelectedCampaign) {
        return (
          <CampaignDetailView
            campaign={activeSelectedCampaign}
            resume={resume}
            campaignNotice={campaignNotice}
            onDismissNotice={() => setCampaignNotice(null)}
            actionCampaignId={campaignAction.id}
            actionType={campaignAction.type}
            onBack={() => setSelectedCampaign(null)}
            onRefresh={loadCampaigns}
            onSendCampaign={handleSendCampaign}
            onCancelCampaign={handleCancelCampaign}
            onDeleteCampaign={handleDeleteCampaign}
          />
        );
      }

      return (
        <CampaignsPage
          campaigns={campaigns}
          campaignsLoading={campaignsLoading}
          resume={resume}
          campaignNotice={campaignNotice}
          onDismissNotice={() => setCampaignNotice(null)}
          actionCampaignId={campaignAction.id}
          actionType={campaignAction.type}
          onRefresh={loadCampaigns}
          onNewCampaign={() => {
            setCampaignNotice(null);
            setCurrentPage('create-campaign');
          }}
          onSelectCampaign={(c) => {
            setCampaignNotice(null);
            setSelectedCampaign(c);
          }}
          onSendCampaign={handleSendCampaign}
          onCancelCampaign={handleCancelCampaign}
        />
      );
    }
    if (currentPage === 'template') {
      return <TemplatePage />;
    }
    if (currentPage === 'analytics') {
      return <AnalyticsPage campaigns={campaigns} />;
    }
    if (currentPage === 'inbox') {
      return (
        <InboxPage
          selectedEmail={selectedEmail}
          filteredEmails={filteredEmails}
          activeFolder={activeFolder}
          searchQuery={searchQuery}
          onSearchQueryChange={setSearchQuery}
          gmailConnected={gmailConnected}
          gmailEmail={gmailEmail}
          syncing={syncing}
          onConnectGmail={connectGmail}
          onSyncEmails={syncEmails}
          onEmailClick={handleEmailClick}
          onBack={handleBack}
          onToggleRead={toggleRead}
          onToggleStar={toggleStar}
          onRefreshEmails={loadEmails}
        />
      );
    }
  };

  const handleSelectPage = (page) => {
    setCurrentPage(page);
    if (page === 'inbox') {
      setActiveFolder('inbox');
      setSelectedEmail(null);
      if (hasLiveScheduledOrSending) {
        loadCampaigns({ silent: true });
      }
    }
    if (page === 'campaigns') {
      setSelectedCampaign(null);
      loadCampaigns({ silent: true });
    }
  };

  const handleSelectFolder = (folderId) => {
    setActiveFolder(folderId);
    setSelectedEmail(null);
    if (folderId === 'sent' && hasLiveScheduledOrSending) {
      loadCampaigns({ silent: true });
    }
  };

  return (
    <div className="flex h-screen bg-white">
      <Sidebar
        currentPage={currentPage}
        activeFolder={activeFolder}
        menuItems={menuItems}
        folders={folders}
        onOpenCompose={() => setIsComposeOpen(true)}
        onSelectPage={handleSelectPage}
        onSelectFolder={handleSelectFolder}
      />

      {/* Main Content */}
      <div className="flex-1 flex flex-col">{renderPage()}</div>

      <ComposeModal
        isOpen={isComposeOpen}
        minimized={composeMinimized}
        onToggleMinimize={() => setComposeMinimized(!composeMinimized)}
        onClose={() => setIsComposeOpen(false)}
        to={composeTo}
        onToChange={setComposeTo}
        subject={composeSubject}
        onSubjectChange={setComposeSubject}
        body={composeBody}
        onBodyChange={setComposeBody}
        attachments={composeAttachments}
        fileInputRef={fileInputRef}
        onAttachmentClick={handleAttachmentClick}
        onFileChange={handleFileChange}
        onRemoveAttachment={removeAttachment}
        onSend={handleSendEmail}
        sending={sending}
      />
    </div>
  );
}
