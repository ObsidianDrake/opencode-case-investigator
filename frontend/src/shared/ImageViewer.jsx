import { useState } from 'react';
import Lightbox from 'yet-another-react-lightbox';
import { Counter, Fullscreen, Thumbnails, Zoom } from 'yet-another-react-lightbox/plugins';
import 'yet-another-react-lightbox/styles.css';
import 'yet-another-react-lightbox/plugins/counter.css';
import 'yet-another-react-lightbox/plugins/thumbnails.css';
import './image-viewer.css';

const labels = {
  Lightbox: '圖片預覽', Close: '關閉圖片預覽', Previous: '上一張', Next: '下一張',
  Slide: '圖片', Carousel: '圖片輪播', 'Photo gallery': '本次提問的圖片',
  '{index} of {total}': '第 {index} 張，共 {total} 張', Thumbnails: '縮圖',
  'Zoom in': '放大', 'Zoom out': '縮小',
  'Enter Fullscreen': '進入全螢幕', 'Exit Fullscreen': '退出全螢幕'
};

export default function ImageViewer({ slides, index, root, close }) {
  const [scale, setScale] = useState(100);
  const multiple = slides.length > 1;
  return <Lightbox open portal={{ root: root || document.body }} close={close} slides={slides} index={index} labels={labels}
    className="case-viewer"
    plugins={multiple ? [Zoom, Fullscreen, Counter, Thumbnails] : [Zoom, Fullscreen]}
    carousel={{ finite: true, padding: '12px' }}
    controller={{ closeOnBackdropClick: true }}
    render={multiple ? {} : { buttonPrev: () => null, buttonNext: () => null }}
    zoom={{ scrollToZoom: true, maxZoomPixelRatio: 4, doubleClickMaxStops: 1 }}
    on={{ zoom: ({ zoom }) => setScale(Math.round(zoom * 100)) }}
    toolbar={{ buttons: ['zoom', <span key="scale" className="viewer-scale">{scale}%</span>, 'fullscreen', 'close'] }}
    thumbnails={{ width: 86, height: 58, borderRadius: 6, gap: 10, padding: 3, imageFit: 'contain' }} />;
}
