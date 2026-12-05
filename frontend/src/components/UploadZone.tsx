import { useCallback, useState } from 'react';
import { Upload, Youtube, Video, Radio } from 'lucide-react';

// NEW-2: callback now accepts rtmpUrl as a third optional parameter
interface Props {
    onUpload: (file: File | null, youtubeUrl?: string, rtmpUrl?: string) => void;
}

export default function UploadZone({ onUpload }: Props) {
    const [selectedFile, setSelectedFile] = useState<File | null>(null);
    const [youtubeUrl,   setYoutubeUrl]   = useState('');
    const [rtmpUrl,      setRtmpUrl]      = useState('');

    const handleDrop = useCallback((e: React.DragEvent) => {
        e.preventDefault();
        if (e.dataTransfer.files?.[0]) validateAndSetFile(e.dataTransfer.files[0]);
    }, []);

    const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        e.preventDefault();
        if (e.target.files?.[0]) validateAndSetFile(e.target.files[0]);
    };

    const validateAndSetFile = (file: File) => {
        if (file.type.startsWith('video/')) setSelectedFile(file);
        else alert('Please upload a valid MP4 or MOV video file.');
    };

    const handleSubmit = () => {
        if (selectedFile || youtubeUrl || rtmpUrl) {
            onUpload(selectedFile, youtubeUrl, rtmpUrl);
        }
    };

    const canSubmit = !!(selectedFile || youtubeUrl || rtmpUrl);

    return (
        <div className="w-full max-w-lg mx-auto mt-20">
            <div className="mb-8">
                <h2 className="text-3xl font-light tracking-tight mb-2">Ingest Media</h2>
                <p className="text-[#c6c6c6] text-sm">Select a local file, YouTube URL, or RTMP stream to begin analysis.</p>
            </div>

            <div className="space-y-6">
                {/* Local File Upload */}
                <div
                    className="ibm-panel p-6 cursor-pointer hover:bg-[#393939] transition-colors"
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={handleDrop}
                    onClick={() => document.getElementById('file-upload')?.click()}
                >
                    <input
                        id="file-upload"
                        type="file"
                        className="hidden"
                        accept="video/mp4,video/quicktime,video/webm"
                        onChange={handleChange}
                    />
                    <div className="flex items-center gap-4 pointer-events-none">
                        <div className="p-3 bg-[#393939]">
                            <Upload className="w-6 h-6 text-[#f4f4f4]" />
                        </div>
                        <div>
                            <h3 className="text-base font-semibold">
                                {selectedFile ? selectedFile.name : 'Upload Local File'}
                            </h3>
                            <p className="text-sm text-[#c6c6c6]">
                                {selectedFile
                                    ? `${(selectedFile.size / 1048576).toFixed(1)} MB`
                                    : 'Drag and drop MP4 / MOV formats.'}
                            </p>
                        </div>
                    </div>
                </div>

                <div className="flex items-center gap-4">
                    <div className="flex-1 h-px bg-[#525252]" />
                    <span className="text-xs text-[#c6c6c6] font-semibold uppercase tracking-widest">OR</span>
                    <div className="flex-1 h-px bg-[#525252]" />
                </div>

                {/* YouTube URL */}
                <div className="ibm-panel p-6">
                    <div className="flex items-center gap-4 mb-4">
                        <div className="p-3 bg-[#393939]">
                            <Youtube className="w-6 h-6 text-[#f4f4f4]" />
                        </div>
                        <div>
                            <h3 className="text-base font-semibold">YouTube URL</h3>
                            <p className="text-sm text-[#c6c6c6]">Analyse a YouTube match video.</p>
                        </div>
                    </div>
                    <input
                        type="text"
                        placeholder="https://www.youtube.com/watch?v=..."
                        value={youtubeUrl}
                        onChange={(e) => setYoutubeUrl(e.target.value)}
                        className="w-full bg-[#161616] border border-[#525252] text-[#f4f4f4] text-sm p-3 outline-none focus:border-[#0f62fe] transition-colors"
                    />
                </div>

                <div className="flex items-center gap-4">
                    <div className="flex-1 h-px bg-[#525252]" />
                    <span className="text-xs text-[#c6c6c6] font-semibold uppercase tracking-widest">OR</span>
                    <div className="flex-1 h-px bg-[#525252]" />
                </div>

                {/* RTMP Stream -- NEW-2 */}
                <div className="ibm-panel p-6">
                    <div className="flex items-center gap-4 mb-4">
                        <div className="p-3 bg-[#393939]">
                            <Radio className="w-6 h-6 text-red-400" />
                        </div>
                        <div>
                            <h3 className="text-base font-semibold">RTMP Live Stream</h3>
                            <p className="text-sm text-[#c6c6c6]">Connect to a live RTMP stream for real-time analysis.</p>
                        </div>
                    </div>
                    <input
                        type="text"
                        placeholder="rtmp://your-server/live/stream-key"
                        value={rtmpUrl}
                        onChange={(e) => setRtmpUrl(e.target.value)}
                        className="w-full bg-[#161616] border border-[#525252] text-[#f4f4f4] text-sm p-3 outline-none focus:border-red-500 transition-colors font-mono"
                    />
                    {rtmpUrl && (
                        <p className="text-[10px] text-red-400 mt-2 flex items-center gap-1">
                            <span className="w-1.5 h-1.5 rounded-full bg-red-500 animate-pulse inline-block" />
                            Live stream — calibration frame will be captured from the live feed
                        </p>
                    )}
                </div>

                {/* Submit */}
                <button
                    onClick={handleSubmit}
                    disabled={!canSubmit}
                    className="w-full py-4 text-sm font-semibold text-white bg-[#0f62fe] hover:bg-blue-600 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center justify-center gap-2"
                >
                    <Video className="w-4 h-4" /> Initialize Engine
                </button>
            </div>
        </div>
    );
}
