// ============================================================
// MODULE: MAIL-CO Frontend Bootstrap Entry Point
// ============================================================
// PURPOSE:
// Mounts the top-level MailCo React application coordinator
// (frontend/App.jsx) into the DOM #root container under
// React.StrictMode.
// ============================================================

import React from 'react';
import ReactDOM from 'react-dom/client';

import App from './App.jsx';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
