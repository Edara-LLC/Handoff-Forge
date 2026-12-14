import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach,vi } from 'vitest';
afterEach(()=>cleanup());
class Observer {observe(){} unobserve(){} disconnect(){}}
vi.stubGlobal('ResizeObserver',Observer);
vi.stubGlobal('matchMedia',()=>({matches:false,addEventListener(){},removeEventListener(){}}));
Object.defineProperty(navigator,'clipboard',{value:{writeText:vi.fn(()=>Promise.resolve())},configurable:true});
if(!window.PointerEvent)window.PointerEvent=MouseEvent as typeof PointerEvent;
