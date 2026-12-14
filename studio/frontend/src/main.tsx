import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@xyflow/react/dist/style.css';

import App from './studio/Shell';
createRoot(document.getElementById('root')!).render(<StrictMode><App/></StrictMode>);

