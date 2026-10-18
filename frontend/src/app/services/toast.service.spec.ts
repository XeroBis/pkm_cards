import { TestBed } from '@angular/core/testing';

import { ToastService } from './toast.service';

describe('ToastService', () => {
  let service: ToastService;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({});
    service = TestBed.inject(ToastService);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('starts with no toasts', () => {
    service.toasts.subscribe((list) => {
      expect(list).toEqual([]);
    });
  });

  it('show adds a toast with an incrementing id and default kind', () => {
    let latest: any[] = [];
    service.toasts.subscribe((list) => (latest = list));

    service.show('Saved');
    expect(latest.length).toBe(1);
    expect(latest[0]).toEqual(expect.objectContaining({ text: 'Saved', kind: 'success' }));

    service.show('Failed', 'error');
    expect(latest.length).toBe(2);
    expect(latest[1].kind).toBe('error');
    expect(latest[1].id).not.toBe(latest[0].id);
  });

  it('dismiss removes only the matching toast', () => {
    let latest: any[] = [];
    service.toasts.subscribe((list) => (latest = list));

    service.show('A');
    service.show('B');
    const firstId = latest[0].id;
    service.dismiss(firstId);

    expect(latest.length).toBe(1);
    expect(latest[0].text).toBe('B');
  });

  it('auto-dismisses after the given duration', () => {
    let latest: any[] = [];
    service.toasts.subscribe((list) => (latest = list));

    service.show('Ephemeral', 'success', 1000);
    expect(latest.length).toBe(1);

    vi.advanceTimersByTime(1000);
    expect(latest.length).toBe(0);
  });
});
