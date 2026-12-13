// ============================================================
// MODULE: MAIL-CO Application Coordinator (frontend/App.jsx)
// ============================================================
// PURPOSE:
// Top-level React application coordinator owning page-level
// navigation, hook composition, initial mount bootstrapping,
// cross-domain callback wiring, and shell layout rendering
// (Sidebar, active page view, and floating ComposeModal).
//
// RESPONSIBILITIES:
// - Own top-level `currentPage` navigation state
// - Compose domain hooks (`useEmails`, `useResume`, `useCampaigns`,
//   `useGmail`, `useCompose`) and wire cross-domain callbacks
// - Bootstrap resume, campaigns, Gmail OAuth status, and mailbox
//   records on initial mount
// - Route the active content pane across the 8 page components
// ============================================================

// SECTION 01: Imports

import React, { useEffect, useState } from 'react';

import { ComposeModal } from './components/emails/ComposeModal.jsx';
import { Sidebar } from './components/layout/Sidebar.jsx';
import { MENU_ITEMS } from './constants/navigation.js';
import { useCampaigns } from './hooks/useCampaigns.js';
import { useCompose } from './hooks/useCompose.js';
import { useEmails } from './hooks/useEmails.js';
import { useGmail } from './hooks/useGmail.js';
import { useResume } from './hooks/useResume.js';
import { AnalyticsPage } from './pages/AnalyticsPage.jsx';
import { CampaignCreationPage } from './pages/CampaignCreationPage.jsx';
import { CampaignDetailView } from './pages/CampaignDetailPage.jsx';
import { CampaignsPage } from './pages/CampaignsPage.jsx';
import { InboxPage } from './pages/InboxPage.jsx';
import { ProfilePage } from './pages/ProfilePage.jsx';
import { TemplatePage } from './pages/TemplatePage.jsx';

// SECTION 02: Root Application Coordinator and Hook Composition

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

  // SECTION 04: Page Routing, Navigation Handlers, and Shell Layout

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
