import { downloadBlob } from './download';

describe('downloadBlob', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('creates an object URL, triggers a click via an anchor, then revokes the URL', () => {
    const blob = new Blob(['content'], { type: 'text/plain' });
    const fakeUrl = 'blob:fake-url';
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn().mockReturnValue(fakeUrl),
      revokeObjectURL: vi.fn(),
    });
    const clickSpy = vi.fn();
    vi.spyOn(document, 'createElement').mockImplementation(() => {
      return { click: clickSpy } as unknown as HTMLAnchorElement;
    });

    downloadBlob(blob, 'file.txt');

    expect(window.URL.createObjectURL).toHaveBeenCalledWith(blob);
    expect(clickSpy).toHaveBeenCalled();
    expect(window.URL.revokeObjectURL).toHaveBeenCalledWith(fakeUrl);
  });
});
