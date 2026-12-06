import { createRoot } from 'react-dom/client';
import App from './App';
import Monitor from './admin/Monitor';
import './styles/workspace.css';
import './auth/login.css';
import './investigations/conversation.css';
import './admin/settings.css';

createRoot(document.getElementById('root')).render(location.pathname.endsWith('/monitor') ? <Monitor /> : <App />);
