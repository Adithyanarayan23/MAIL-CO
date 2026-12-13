// ============================================================
// MODULE: MAIL-CO Transitional Root Frontend Coordinator
// ============================================================
// PURPOSE:
// Coordinates top-level application navigation, hook composition,
// sidebar layout, and the floating compose modal while delegating
// domain state to frontend/hooks/* and views to frontend/pages/*.
//
// TRANSITIONAL NOTE (Subphase D):
// - Services, constants, and utilities live in frontend/{services,constants,utils}/
// - Page components live in frontend/pages/
// - Shared UI components (Sidebar, ComposeModal, StatusBadge, CampaignCard,
//   CampaignStatsGrid, CampaignNoticeBanner, InboxToolbar, EmailListView)
//   live in frontend/components/
// - Custom domain & lifecycle hooks (useLatest, useResume, useEmails,
//   useGmail, useCompose, useCampaigns) live in frontend/hooks/
// - Entry-point migration to frontend/App.jsx is scheduled for Subphase E.
// ============================================================

// SECTION 01: Imports and Transitional Re-Exports

import React, { useEffect, useState } from 'react';

import { ComposeModal } from './frontend/components/emails/ComposeModal.jsx';
import { Sidebar } from './frontend/components/layout/Sidebar.jsx';
import { MENU_ITEMS } from './frontend/constants/navigation.js';
import { useCampaigns } from './frontend/hooks/useCampaigns.js';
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

// SECTION 02: Root Application Component and Hook Composition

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

  // Campaign state, passive polling, and mutation handlers
  const {
    campaigns,
    activeSelectedCampaign,
    campaignsLoading,
    campaignAction,
    campaignNotice,
    hasLiveScheduledOrSending,
    loadCampaigns,
    handleCreateCampaign,
    handleSendCampaign,
    handleCancelCampaign,
    handleDeleteCampaign,
    dismissCampaignNotice,
    clearSelectedCampaign,
    selectCampaign,
  } = useCampaigns({
    refreshEmails: loadEmails,
    isPollingEnabled: currentPage === 'campaigns',
    onCampaignCreated: () => setCurrentPage('campaigns'),
  });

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

  // SECTION 03: Navigation Metadata and Initial Bootstrap

  const menuItems = MENU_ITEMS;

  // Load resume, campaigns, Gmail status, and emails on mount
  useEffect(() => {
    loadResume();
    loadCampaigns();
    checkGmailStatus();
    loadEmails();
  }, [loadResume, loadCampaigns, checkGmailStatus, loadEmails]);

  // SECTION 04: Page Routing and Shell Layout Rendering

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
      if (activeSelectedCampaign) {
        return (
          <CampaignDetailView
            campaign={activeSelectedCampaign}
            resume={resume}
            campaignNotice={campaignNotice}
            onDismissNotice={dismissCampaignNotice}
            actionCampaignId={campaignAction.id}
            actionType={campaignAction.type}
            onBack={clearSelectedCampaign}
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
          onDismissNotice={dismissCampaignNotice}
          actionCampaignId={campaignAction.id}
          actionType={campaignAction.type}
          onRefresh={loadCampaigns}
          onNewCampaign={() => {
            dismissCampaignNotice();
            setCurrentPage('create-campaign');
          }}
          onSelectCampaign={selectCampaign}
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
      clearSelectedCampaign();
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
