import { createRoot } from 'react-dom/client';
import App from './App';
import Settings from './admin/Settings';
import { currentSettingsSection } from './admin/SettingsHeader';
import './styles/workspace.css';
import './auth/login.css';
import './investigations/conversation.css';
import './admin/settings.css';

const section = currentSettingsSection();
createRoot(document.getElementById('root')).render(section ? <Settings initialSection={section} /> : <App />);
