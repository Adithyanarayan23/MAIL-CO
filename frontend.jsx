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
import { MENU_ITEMS } from './frontend/constants/navigation.js';
import { useCompose } from './frontend/hooks/useCompose.js';
import { useEmails } from './frontend/hooks/useEmails.js';
import { useGmail } from './frontend/hooks/useGmail.js';
import { useResume } from './frontend/hooks/useResume.js';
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

  // Mailbox state and actions
  const {
    activeFolder,
    selectedEmail,
    searchQuery,
    setSearchQuery,
    filteredEmails,
    folders,
    loadEmails,
    toggleStar,
    toggleRead,
    handleEmailClick,
    clearSelectedEmail,
    selectFolder,
    resetToInbox,
  } = useEmails();

  // Resume state and actions
  const {
    resume,
    resumeLoading,
    loadResume,
    handleResumeUpload,
    handleResumeRemove,
  } = useResume();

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

  // Gmail OAuth and sync state
  const {
    gmailConnected,
    gmailEmail,
    syncing,
    checkGmailStatus,
    connectGmail,
    syncEmails,
  } = useGmail({ refreshEmails: loadEmails });

  // Compose modal state and actions
  const {
    isComposeOpen,
    composeMinimized,
    composeTo,
    setComposeTo,
    composeSubject,
    setComposeSubject,
    composeBody,
    setComposeBody,
    composeAttachments,
    sending,
    fileInputRef,
    openCompose,
    closeCompose,
    toggleComposeMinimized,
    handleAttachmentClick,
    handleFileChange,
    removeAttachment,
    handleSendEmail,
  } = useCompose({ refreshEmails: loadEmails });

  // SECTION 03: Navigation Metadata and Lifecycle Effects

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

  // SECTION 04: Campaign Refresh Coordination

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

  // SECTION 05: Campaign Action Handlers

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

  // SECTION 06: Page Routing and Shell Layout Rendering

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
          onBack={clearSelectedEmail}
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
      resetToInbox();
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
    selectFolder(folderId);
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
        onOpenCompose={openCompose}
        onSelectPage={handleSelectPage}
        onSelectFolder={handleSelectFolder}
      />

      {/* Main Content */}
      <div className="flex-1 flex flex-col">{renderPage()}</div>

      <ComposeModal
        isOpen={isComposeOpen}
        minimized={composeMinimized}
        onToggleMinimize={toggleComposeMinimized}
        onClose={closeCompose}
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
