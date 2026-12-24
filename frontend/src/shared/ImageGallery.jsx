import { lazy, Suspense, useEffect, useState } from 'react';
import './preview-image.css';

const ImageViewer = lazy(() => import('./ImageViewer'));

export default function ImageGallery({ images, renderItem }) {
  const [previews, setPreviews] = useState(new Map());
  const [viewer, setViewer] = useState(null);

  // Saved messages already contain data URLs. Drafts and pending replies contain Files.
  useEffect(() => {
    const readers = [];
    if (previews.size) {
      setPreviews(current => new Map([...current].filter(([file]) => images.includes(file))));
    }
    for (const image of images) {
      if (!(image instanceof File) || previews.has(image)) continue;
      const reader = new FileReader();
      reader.onload = () => setPreviews(current => new Map(current).set(image, reader.result));
      reader.onerror = () => setPreviews(current => new Map(current).set(image, null));
      reader.readAsDataURL(image);
      readers.push(reader);
    }
    return () => readers.forEach(reader => reader.abort());
  }, [images]);

  const slides = images.map((image, index) => ({
    src: image instanceof File ? previews.get(image) : image,
    alt: `第 ${index + 1} 張圖片`
  }));
  const ready = slides.every(slide => slide.src);
  return <>
    {slides.map(({ src, alt }, index) => renderItem(
      <button type="button" className="image-thumbnail" aria-label={'放大預覽' + alt}
        aria-haspopup="dialog" disabled={!ready} onClick={event => setViewer({ slides, index, root: event.currentTarget.closest('dialog') })}>
        {src === null ? '讀取失敗' : src && <img src={src} alt={alt} />}
      </button>, index
    ))}
    {viewer && <Suspense fallback={<span role="status">正在載入圖片預覽…</span>}>
      <ImageViewer {...viewer} close={() => setViewer(null)} />
    </Suspense>}
  </>;
}
