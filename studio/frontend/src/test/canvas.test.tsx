import { fireEvent,render,screen,waitFor } from '@testing-library/react';
import { describe,it,expect,vi } from 'vitest';
import { Workflow } from '../components/Workflow';

describe('real React Flow canvas',()=>{
 it('moves a controlled node with a mouse drag while retaining all fixed connections',async()=>{
  render(<Workflow run={null} cursor={-1} selection={null} onSelect={vi.fn()}/>);
  const card=await screen.findByTestId('agent-logs');
  const node=card.closest('.react-flow__node') as HTMLElement;
  expect(node).toHaveClass('draggable');
  const original=node.style.transform;
  // Vitest wraps Window; assign view after jsdom's constructor type check.
  const mouse=(target:Element|Window,type:string,x:number,y:number,buttons:number)=>{const event=new MouseEvent(type,{clientX:x,clientY:y,button:0,buttons,bubbles:true,cancelable:true});Object.defineProperty(event,'view',{value:window});fireEvent(target,event);};
  mouse(card,'mousedown',350,50,1);
  mouse(card,'mousemove',410,75,1);
  mouse(card,'mousemove',470,100,1);
  mouse(card,'mouseup',470,100,0);
  await waitFor(()=>expect(node.style.transform).not.toBe(original));
  expect(document.querySelectorAll('.react-flow__node')).toHaveLength(6);
  expect(document.querySelectorAll('.react-flow__handle.connectable')).toHaveLength(0);
  expect(JSON.parse(localStorage.getItem('hff-layout-v1')??'{}').logs.x).toBeGreaterThan(350);
 });
});
