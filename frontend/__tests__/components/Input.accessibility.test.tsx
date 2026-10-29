import React, { createRef } from 'react';
import { render, screen } from '@testing-library/react';
import { Input } from '@/components/ui/Input';

it('associates labels with distinct generated input ids', () => {
  render(<><Input label="存档名称" /><Input label="存档备注" /></>);
  const name = screen.getByLabelText('存档名称');
  const note = screen.getByLabelText('存档备注');
  expect(name).toHaveAttribute('id');
  expect(name.id).toBeTruthy();
  expect(note.id).toBeTruthy();
  expect(name.id).not.toBe(note.id);
});

it('preserves explicit ids and forwarded refs while associating the label', () => {
  const ref = createRef<HTMLInputElement>();
  render(<Input id="explicit-save-name" label="存档名称" ref={ref} />);
  const input = screen.getByLabelText('存档名称');
  expect(input).toHaveAttribute('id', 'explicit-save-name');
  expect(ref.current).toBe(input);
});
