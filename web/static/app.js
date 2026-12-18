// Subgeneratorr - Web UI Client

let selectedFiles = [];
let currentPath = '/media';
let currentFolder = '/media'; // Track which folder files are selected from
let currentBatchId = null;
let pollInterval = null;
let pollCount = 0;
let currentMaxPolls = 200; // Dynamic per-batch; default 200 polls × 3s = 10 minutes
let onlyFoldersWithVideos = false; // Default to fast, unfiltered browsing
let isInitialLoad = true; // Flag to prevent clearing keyterms on initial page load
let currentPathHasSubdirs = false; // True when current view has subdirectories (not a leaf file listing)
let searchDebounceTimer = null; // Debounce timer for API-backed search
let estimateDebounceTimer = null; // Debounce timer for cost estimation

let serverDefaults = {
    default_language: 'en',
    default_model: 'nova-3',
    providers: { anthropic: null, openai: null, google: null }
};

// Chunked batch processing
const CHUNK_SIZE = 25;
const AVG_DURATION = 2700; // Average media file duration in seconds (~45 min)
// Deepgram Nova-3 $/minute, injected by index.html from core/transcribe.py
// (published pay-as-you-go rates; keyterms and redaction are per-minute add-ons).
const DEEPGRAM_PRICING = window.DEEPGRAM_PRICING ||
    { monolingual: 0.0043, multilingual: 0.0052, keyterm: 0.0013, redaction: 0.002 };

// /api/estimate body: engine plus the options that change the Deepgram rate.
function estimateRequestBody(files) {
    return {
        files,
        engine: getSelectedEngine(),
        language: document.getElementById('language')?.value,
        keyterms: Boolean(document.getElementById('keyTerms')?.value.trim()),
        redact: Boolean(document.getElementById('redact')?.checked),
    };
}

// Per-minute Deepgram rate for the options currently selected in the form.
function deepgramRate() {
    const language = document.getElementById('language')?.value;
    let rate = language === 'multi' ? DEEPGRAM_PRICING.multilingual : DEEPGRAM_PRICING.monolingual;
    if (document.getElementById('keyTerms')?.value.trim()) rate += DEEPGRAM_PRICING.keyterm;
    if (document.getElementById('redact')?.checked) rate += DEEPGRAM_PRICING.redaction;
    return rate;
}
let chunkState = { queue: [], baseBody: null };
let currentChunkIndex = 0;
let chunkResults = [];       // Accumulated results across chunks
let totalChunkCount = 0;
let chunkTotalFiles = 0;     // Total files across all chunks
let chunkEstimateData = null; // Cost/duration estimate for extrapolation

// Language the user wants subtitles in (the transcription language select).
// Sent with browse/search/scan so an embedded track in another language still
// shows the file as missing subtitles; auto/multi accept any language.
function selectedSubtitleLanguage() {
    return document.getElementById('language')?.value || '';
}

function subtitleLanguageParam() {
    const language = selectedSubtitleLanguage();
    return language ? `&language=${encodeURIComponent(language)}` : '';
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
}

/* ============================================
   INITIALIZATION
   ============================================ */

document.addEventListener('DOMContentLoaded', function() {
    // Initialize theme
    initTheme();

    // Load config
    fetch('/api/config')
        .then(r => r.json())
        .then(config => {
            serverDefaults = {
                default_language: config.default_language || 'en',
                default_model: config.default_model || 'nova-3',
                providers: {
                    anthropic: config.anthropic_api_key_configured || false,
                    openai: config.openai_api_key_configured || false,
                    google: config.google_api_key_configured || false
                }
            };

            if (!shouldLoadSaved) {
                const languageSelect = document.getElementById('language');
                if (languageSelect) setTranscriptionLanguage(serverDefaults.default_language);
                setDefaultModel(serverDefaults.default_model);
            }
        })
        .catch(err => console.error('Failed to load config:', err));

    // Check if we should load saved settings — only if rememberSettings was checked
    const savedSettings = localStorage.getItem('deepgramSettings');
    let shouldLoadSaved = false;

    if (savedSettings !== null) {
        try {
            const parsed = JSON.parse(savedSettings);
            // Only restore settings if rememberSettings was explicitly enabled
            shouldLoadSaved = parsed.rememberSettings === true ||
                              (parsed.rememberSettings === undefined && savedSettings !== null);
        } catch (e) {
            shouldLoadSaved = false;
        }
    }

    let initialPath = '/media'; // Default path

    if (shouldLoadSaved) {
        // Load saved settings (including folder path and keyterms)
        const restoredPath = loadSavedSettings();
        if (restoredPath) {
            initialPath = restoredPath;
        }
    } else {
        // Apply default settings and clear keyterms
        applyDefaultSettings();
        clearKeytermField();
        // Clear any stale saved settings if rememberSettings wasn't enabled
        if (savedSettings !== null) {
            localStorage.removeItem('deepgramSettings');
        }
    }

    // Hide transcript options
    document.getElementById('transcriptOptions').style.display = 'none';

    // Wire up buttons/inputs that were previously inline handlers
    const gearBtnEl = document.getElementById('gearBtn');
    if (gearBtnEl) gearBtnEl.addEventListener('click', toggleGearPopover);

    const themeToggleBtnEl = document.getElementById('themeToggleBtn');
    if (themeToggleBtnEl) themeToggleBtnEl.addEventListener('click', toggleTheme);

    const submitBtnEl = document.getElementById('submitBtn');
    if (submitBtnEl) submitBtnEl.addEventListener('click', submitBatch);

    // cancelBtn handler is set dynamically (it switches between cancelJob / cancelChunkedBatch /
    // cancelLibraryScan depending on mode), so we leave it as .onclick assignments in context code.
    const cancelBtnEl = document.getElementById('cancelBtn');
    if (cancelBtnEl) cancelBtnEl.onclick = cancelJob;

    const fileSearchEl = document.getElementById('fileSearch');
    if (fileSearchEl) fileSearchEl.addEventListener('input', function() { filterBrowserItems(this.value); });

    const searchClearEl = document.getElementById('searchClear');
    if (searchClearEl) searchClearEl.addEventListener('click', clearFileSearch);

    const selectAllBtnEl = document.getElementById('selectAllBtn');
    if (selectAllBtnEl) selectAllBtnEl.addEventListener('click', selectAllInFolder);

    const clearSelectionBtnEl = document.getElementById('clearSelectionBtn');
    if (clearSelectionBtnEl) clearSelectionBtnEl.addEventListener('click', selectNone);

    initCollapsibleSections();

    const aiConfigToggleBtnEl = document.getElementById('aiConfigToggleBtn');
    if (aiConfigToggleBtnEl) aiConfigToggleBtnEl.addEventListener('click', toggleAiConfig);

    const languageSelectEl = document.getElementById('language');
    if (languageSelectEl) languageSelectEl.addEventListener('change', function() {
        updateKeytermAvailability();
        updateIntelligenceAvailability();
    });

    const onlyFoldersEl = document.getElementById('onlyFoldersWithVideos');
    if (onlyFoldersEl) onlyFoldersEl.addEventListener('change', toggleFolderFilter);

    const rememberSettingsEl = document.getElementById('rememberSettings');
    if (rememberSettingsEl) rememberSettingsEl.addEventListener('change', toggleRememberSettings);

    const redactEl = document.getElementById('redact');
    if (redactEl) redactEl.addEventListener('change', toggleRedactOptions);

    const findReplaceEl = document.getElementById('findReplace');
    if (findReplaceEl) findReplaceEl.addEventListener('change', toggleReplaceOptions);

    const enableTranscriptEl = document.getElementById('enableTranscript');
    if (enableTranscriptEl) enableTranscriptEl.addEventListener('change', toggleTranscriptOptions);

    const utterancesEl = document.getElementById('utterances');
    if (utterancesEl) utterancesEl.addEventListener('change', toggleUttSplit);

    const enableSearchEl = document.getElementById('enableSearch');
    if (enableSearchEl) enableSearchEl.addEventListener('change', toggleSearchTerms);

    // Engine selector (v3.0.0 local engine): gate options by capability
    document.querySelectorAll('input[name="engine"]').forEach(radio => {
        radio.addEventListener('change', applyEngineGating);
    });
    loadEngineCapabilities().then(() => {
        applyServerDefaults();
        applyEngineGating();
    });

    const uttSplitEl = document.getElementById('uttSplit');
    if (uttSplitEl) uttSplitEl.addEventListener('input', function() {
        const display = document.getElementById('uttSplitValue');
        if (display) display.textContent = parseFloat(this.value).toFixed(1) + 's';
    });

    // Setup event delegation for directory items
    document.getElementById('directoryList').addEventListener('click', function(e) {
        // Prevent clicks on file checkboxes and labels from triggering directory navigation
        if (e.target.tagName === 'INPUT' || e.target.tagName === 'LABEL') {
            return;
        }

        // Find the directory-item
        let dirItem = null;
        if (e.target.classList && e.target.classList.contains('directory-item') && e.target.hasAttribute('data-path')) {
            dirItem = e.target;
        } else {
            dirItem = e.target.closest('.directory-item[data-path]');
        }

        if (dirItem) {
            const path = dirItem.getAttribute('data-path');
            if (path) {
                browseDirectories(path);
            }
        }
    });

    // Automatically load directory on page load
    browseDirectories(initialPath);

    // Setup keyboard shortcuts
    setupKeyboardShortcuts();
    
    // Setup LLM provider change handler
    const llmProvider = document.getElementById('llmProvider');
    if (llmProvider && window.SubgenOllama) {
        // Ollama: the model <select> lists the server's installed models
        const keytermModelSelect = document.getElementById('llmModel');
        keytermOllama = window.SubgenOllama.attach({
            select: keytermModelSelect,
            textInput: document.getElementById('llmOllamaModel'),
            hostInput: document.getElementById('llmOllamaHost'),
            refreshBtn: document.getElementById('llmOllamaRefresh'),
            statusEl: document.getElementById('llmOllamaStatus'),
            isActive: () => llmProvider.value === 'ollama',
            onChange: () => {
                keytermModelSelect.dispatchEvent(new Event('change'));
                checkApiKeyStatus();
            },
        });
    }
    if (llmProvider) {
        llmProvider.addEventListener('change', (e) => {
            const provider = e.target.value;
            const modelSelect = document.getElementById('llmModel');
            const isOllama = provider === 'ollama';
            document.getElementById('llmOllamaHostGroup')?.classList.toggle('hidden', !isOllama);
            if (isOllama && keytermOllama) {
                modelSelect.innerHTML = '';
                keytermOllama.refresh();
                return;
            }
            if (keytermOllama) keytermOllama.deactivate();

            modelSelect.innerHTML = llmModelsFor(provider).map(m =>
                `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)} (${escapeHtml(m.hint)})</option>`
            ).join('');
            
            // Trigger change event to update API key status check and cost estimate
            modelSelect.dispatchEvent(new Event('change'));
        });

        // Initialize with correct models for default provider on page load
        llmProvider.dispatchEvent(new Event('change'));
    }
    
    // Setup Generate Keyterms button handler
    const generateBtn = document.getElementById('generateKeytermsBtn');
    if (generateBtn) {
        generateBtn.addEventListener('click', handleGenerateKeyterms);
    }

    // Update AI model display label and cost estimate when provider/model changes
    const modelSelect = document.getElementById('llmModel');
    if (modelSelect) {
        modelSelect.addEventListener('change', updateAiModelDisplay);
        modelSelect.addEventListener('change', updateKeytermCostEstimate);
    }
    if (llmProvider) {
        llmProvider.addEventListener('change', function() {
            // Delay to let model options update first
            setTimeout(updateAiModelDisplay, 0);
        });
    }

    // Check API key status on page load
    checkApiKeyStatus();

    // Initialize keyterm cost estimate
    updateKeytermCostEstimate();

    // Re-check API key status when provider changes
    if (llmProvider) {
        llmProvider.addEventListener('change', checkApiKeyStatus);
    }

    // Initialize keyterm availability state on page load
    updateKeytermAvailability();

    // Handle auto-clear files checkbox
    const autoClearFilesCheckbox = document.getElementById('autoClearFiles');
    if (autoClearFilesCheckbox) {
        autoClearFilesCheckbox.addEventListener('change', function() {
            localStorage.setItem('autoClearFiles', this.checked);
        });
    }

    // Check for saved library scan data and update gear menu
    updateGearMenuScanState();

    // Check for active chunk state (mid-chunk recovery on page reload)
    const activeChunk = loadActiveChunkState();
    if (activeChunk && activeChunk.activeBatchId) {
        // Restore chunk state and reconnect
        currentBatchId = activeChunk.activeBatchId;
        chunkState.queue = activeChunk.queue;
        chunkState.baseBody = activeChunk.baseBody;
        currentChunkIndex = activeChunk.currentChunkIndex;
        chunkResults = activeChunk.chunkResults;
        chunkTotalFiles = activeChunk.totalFiles;
        totalChunkCount = activeChunk.totalChunkCount;
        chunkEstimateData = activeChunk.estimateData;

        const chunkSize = chunkState.queue[currentChunkIndex]?.length || CHUNK_SIZE;
        updateUnifiedStatus(`Reconnecting to chunk ${currentChunkIndex + 1}/${totalChunkCount}...`, true, 0);
        const cancelBtn = document.getElementById('cancelBtn');
        if (cancelBtn) cancelBtn.style.display = '';
        const submitBtn = document.getElementById('submitBtn');
        if (submitBtn) submitBtn.disabled = true;
        startChunkMonitoring(currentBatchId, chunkSize);
    }

    const activeScan = loadActiveLibraryScanState();
    if ((!activeChunk || !activeChunk.activeBatchId) && activeScan && activeScan.taskId) {
        reconnectLibraryScan(activeScan.taskId);
    }

    // Language and redaction change the Deepgram per-minute rate
    ['language', 'redact'].forEach(id => {
        document.getElementById(id)?.addEventListener('change', calculateEstimatesAuto);
    });

    // Update cost estimate when keyterms change
    const keytermsField = document.getElementById('keyTerms');
    if (keytermsField) {
        let isAutoLoading = false; // Flag to track programmatic changes
        let autoSaveTimeout = null; // Debounce timer for auto-save

        keytermsField.addEventListener('input', function(e) {
            if (selectedFiles.length > 0) {
                calculateEstimatesAuto();
            }
            // Update button state when user manually edits keyterms
            updateGenerateKeytermButtonState();

            // Only trigger auto-save and label reset if this is a manual edit (not programmatic)
            if (!isAutoLoading) {
                // Reset label ONLY if it shows auto-loaded or generated (not if it shows "saved")
                const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
                if (keyTermsLabel && (keyTermsLabel.textContent.includes('auto-loaded') || keyTermsLabel.textContent.includes('generated')) && !keyTermsLabel.textContent.includes('saved')) {
                    resetKeytermLabel();
                }

                // Auto-save after user stops typing (debounced)
                if (autoSaveTimeout) {
                    clearTimeout(autoSaveTimeout);
                }

                autoSaveTimeout = setTimeout(() => {
                    autoSaveKeyterms();
                }, 1500); // Wait 1.5 seconds after user stops typing
            }
        });

        // Store the flag on the field for access in other functions
        keytermsField._isAutoLoading = () => isAutoLoading;
        keytermsField._setAutoLoading = (value) => { isAutoLoading = value; };
    }
});

/* ============================================
   BREADCRUMB NAVIGATION
   ============================================ */

function updateBreadcrumb(path) {
    const breadcrumb = document.getElementById('breadcrumb');
    if (!breadcrumb) return;  // Exit early if breadcrumb element doesn't exist

    const parts = path.split('/').filter(p => p.length > 0);
    let html = '';
    
    // Start breadcrumb at /media (the MEDIA_ROOT)
    if (parts.length === 0 || path === '/media') {
        html = `<span class="breadcrumb-item current">media</span>`;
    } else {
        // Show "media" as clickable root
        html = `<button class="breadcrumb-item" onclick="navigateToPath('/media')" aria-label="Navigate to media root">media</button>`;
        
        // Build path starting after /media
        let currentPath = '/media';
        const mediaIndex = parts.indexOf('media');
        const relevantParts = mediaIndex >= 0 ? parts.slice(mediaIndex + 1) : parts;
        
        relevantParts.forEach((part, index) => {
            currentPath += '/' + part;
            const isLast = index === relevantParts.length - 1;
            const escapedPart = escapeHtml(part);
            
            html += `<span class="breadcrumb-separator">/</span>`;
            
            if (isLast) {
                html += `<span class="breadcrumb-item current">${escapedPart}</span>`;
            } else {
                const pathCopy = currentPath;
                const escapedPath = pathCopy
                    .replace(/&/g, '&amp;')
                    .replace(/"/g, '&quot;')
                    .replace(/'/g, '&#39;');
                html += `<button class="breadcrumb-item" onclick="navigateToPath('${escapedPath}')">${escapedPart}</button>`;
            }
        });
    }
    
    breadcrumb.innerHTML = html;
}

function navigateToPath(path) {
    // Ensure path is at least /media
    if (!path || path === '/' || path === '') {
        path = '/media';
    }
    browseDirectories(path);
}

/* ============================================
   DIRECTORY BROWSING
   ============================================ */

async function browseDirectories(path) {
    // Exit library scan view when navigating
    isLibraryScanView = false;

    currentPath = path;
    const directoryList = document.getElementById('directoryList');
    const showAll = true;

    // Clear search filter when navigating
    const searchInput = document.getElementById('fileSearch');
    if (searchInput) {
        searchInput.value = '';
        const searchClear = document.getElementById('searchClear');
        if (searchClear) searchClear.style.display = 'none';
    }

    // Clear selection when navigating to a different folder (Group B: Folder Scope)
    if (path !== currentFolder && selectedFiles.length > 0) {
        selectedFiles = [];
        currentFolder = path;
        updateSelectionStatus();
    }

    // Clear keyterms when navigating directories (but not on initial load if settings are restored)
    if (!isInitialLoad) {
        clearKeytermField();
    } else {
        isInitialLoad = false; // Reset flag after first load
    }

    updateBreadcrumb(path);
    
    // Show skeleton loader
    let skeleton = document.getElementById('skeleton');
    if (!skeleton) {
        skeleton = document.createElement('div');
        skeleton.id = 'skeleton';
        skeleton.className = 'skeleton-loader';
        skeleton.innerHTML = '<div class="skeleton-item"></div><div class="skeleton-item"></div><div class="skeleton-item"></div>';
        directoryList.appendChild(skeleton);
    }
    skeleton.classList.remove('hidden');
    skeleton.style.display = 'block';
    directoryList.style.display = 'block';
    
    try {
        const response = await fetch(`/api/browse?path=${encodeURIComponent(path)}&show_all=${showAll}&only_folders_with_videos=${onlyFoldersWithVideos}${subtitleLanguageParam()}`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const data = await response.json();
        
        // Hide skeleton loader
        skeleton = document.getElementById('skeleton');
        if (skeleton) {
            skeleton.classList.add('hidden');
            skeleton.style.display = 'none';
        }
        
        let html = '';
        
        // Add parent directory link if not at root
        if (data.parent_path) {
            html += `
                <button class="browser-item directory-item" data-path="${data.parent_path.replace(/"/g, '&quot;')}">
                    <span class="item-icon">↑</span>
                    <span class="item-name">Go to parent directory</span>
                </button>
            `;
        }
        
        // Add subdirectories
        if (data.directories.length > 0) {
            html += '<div class="browser-section">';
            data.directories.forEach(dir => {
                const escapedDirName = escapeHtml(dir.name);
                html += `
                    <button class="browser-item directory-item" data-path="${dir.path.replace(/"/g, '&quot;')}" data-video-count="${dir.video_count}">
                        <span class="item-icon">📁</span>
                        <span class="item-name">${escapedDirName}</span>
                        <span class="item-action">→</span>
                    </button>
                `;
            });
            html += '</div>';
        }
        
        // Update folder count display
        const folderCount = document.getElementById('folderCount');
        if (folderCount) {
            const folderText = data.directories.length === 1 ? 'folder' : 'folders';
            folderCount.textContent = `${data.directories.length} ${folderText}`;
        }
        
        // Add media files with checkboxes
        if (data.files.length > 0) {
            html += '<h3 class="section-header">Media</h3>';
            html += '<div class="browser-section">';
            data.files.forEach((file, index) => {
                const isSelected = selectedFiles.includes(file.path);
                const statusIcon = getStatusIcon(file);
                const escapedPath = file.path.replace(/"/g, '&quot;');
                const escapedFileName = escapeHtml(file.name);
                html += `
                    <label class="browser-item browser-file ${isSelected ? 'selected' : ''}" data-has-subtitles="${file.has_subtitles ? 'true' : 'false'}">
                        <input type="checkbox" class="item-checkbox" id="file-${index}" value="${escapedPath}"
                               ${isSelected ? 'checked' : ''}
                               onchange="toggleFileSelection(this.value)">
                        ${statusIcon}
                        <span class="item-name">${escapedFileName}</span>
                    </label>
                `;
            });
            html += '</div>';
        }
        
        if (data.directories.length === 0 && data.files.length === 0) {
            html += `
                <div class="empty-state">
                    <div class="empty-icon">
                        <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>
                        </svg>
                    </div>
                    <h3 class="empty-title">No media found</h3>
                    <p class="empty-message">This folder doesn't contain any supported media files</p>
                </div>
            `;
        }
        
        directoryList.innerHTML = html;
        currentPathHasSubdirs = data.directories.length > 0;

        updateSelectionStatus();
        
    } catch (error) {
        console.error('Browse error:', error);
        const skeletonEl = document.getElementById('skeleton');
        if (skeletonEl) {
            skeletonEl.classList.add('hidden');
            skeletonEl.style.display = 'none';
        }
        directoryList.innerHTML = `<div style="color: var(--color-red); text-align: center; padding: var(--space-l);">Error: ${escapeHtml(error.message)}</div>`;
        showToast('error', `Failed to browse directory: ${error.message}`);
    }
}

function getStatusIcon(file) {
    if (file.has_subtitles) {
        return '<span class="item-status" data-status="complete" title="Has subtitles" aria-label="Has subtitles"></span>';
    } else {
        return '<span class="item-status" data-status="missing" title="Missing subtitles" aria-label="Missing subtitles"></span>';
    }
}

/* ============================================
   FILE SELECTION
   ============================================ */

function toggleFileSelection(filePath) {
    const index = selectedFiles.indexOf(filePath);
    if (index > -1) {
        selectedFiles.splice(index, 1);
    } else {
        // Group B: Set current folder when first file is selected
        if (selectedFiles.length === 0) {
            currentFolder = currentPath;
        }
        selectedFiles.push(filePath);
    }
    updateSelectionStatus();
    
    // Update visual selection
    document.querySelectorAll('.browser-file').forEach(item => {
        const checkbox = item.querySelector('input[type="checkbox"]');
        if (checkbox && checkbox.value === filePath) {
            if (index === -1) {
                item.classList.add('selected');
            } else {
                item.classList.remove('selected');
            }
        }
    });
    
    // Calculate estimates and handle keyterms
    if (selectedFiles.length > 0) {
        calculateEstimatesAuto();
        // Auto-load keyterms for the first selected file
        loadKeytermsForSelection();
        // Update keyterm cost estimate
        updateKeytermCostEstimate();
    } else {
        // Clear keyterms when no files are selected
        clearKeytermField();
        const costPrimary = document.getElementById('costPrimary');
        const costSecondary = document.getElementById('costSecondary');
        costPrimary.textContent = '0 files selected';
        costSecondary.textContent = 'Select videos to see estimates';
        // Clear keyterm cost estimate
        updateKeytermCostEstimate();
    }
}

/* ============================================
   FOLDER FILTERING
   ============================================ */

function toggleFolderFilter() {
    const checkbox = document.getElementById('onlyFoldersWithVideos');
    onlyFoldersWithVideos = checkbox.checked;

    // Reload current directory with new filter
    browseDirectories(currentPath);

    const filterText = onlyFoldersWithVideos ? 'Showing folders with media only' : 'Showing all folders';
    showToast('info', filterText);
}

/* ============================================
   FILE SEARCH / FILTER
   ============================================ */

function filterBrowserItems(query) {
    const searchClear = document.getElementById('searchClear');
    searchClear.style.display = query ? 'block' : 'none';

    // At a leaf directory (files in DOM, no subdirs): filter in place
    if (!currentPathHasSubdirs) {
        _filterBrowserItemsDOM(query);
        return;
    }

    // At a parent directory: use API search with debounce
    if (searchDebounceTimer) clearTimeout(searchDebounceTimer);

    if (!query) {
        // Query cleared — restore normal directory listing
        browseDirectories(currentPath);
        return;
    }
    if (query.trim().length < 2) {
        // Too short to search yet — wait for more input without modifying the view
        return;
    }

    searchDebounceTimer = setTimeout(() => _searchBrowserAPI(query.trim()), 300);
}

function _filterBrowserItemsDOM(query) {
    const normalizedQuery = query.toLowerCase().trim();
    const items = document.querySelectorAll('#directoryList .browser-item');
    items.forEach(item => {
        if (item.querySelector('.item-name')?.textContent === 'Go to parent directory') return;
        const name = item.querySelector('.item-name')?.textContent?.toLowerCase() || '';
        item.style.display = name.includes(normalizedQuery) ? '' : 'none';
    });
    document.querySelectorAll('#directoryList .section-header').forEach(header => {
        const section = header.nextElementSibling;
        if (section?.classList.contains('browser-section')) {
            const visibleItems = section.querySelectorAll('.browser-item:not([style*="display: none"])');
            header.style.display = visibleItems.length > 0 ? '' : 'none';
            section.style.display = visibleItems.length > 0 ? '' : 'none';
        }
    });
}

async function _searchBrowserAPI(query) {
    const directoryList = document.getElementById('directoryList');
    directoryList.innerHTML = '<div style="text-align:center; padding: var(--space-l); color: var(--text-secondary);">Searching...</div>';

    try {
        const response = await fetch(`/api/search?q=${encodeURIComponent(query)}${subtitleLanguageParam()}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();

        if (data.directories.length === 0 && data.files.length === 0) {
            directoryList.innerHTML = `
                <div class="empty-state">
                    <div class="empty-icon">
                        <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <circle cx="11" cy="11" r="8"></circle>
                            <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
                        </svg>
                    </div>
                    <h3 class="empty-title">No results</h3>
                    <p class="empty-message">Nothing matching "${escapeHtml(query)}"</p>
                </div>`;
            return;
        }

        let html = '';
        if (data.directories.length > 0) {
            html += '<div class="browser-section">';
            data.directories.forEach(dir => {
                const escapedDirName = escapeHtml(dir.name);
                const contextHtml = dir.context
                    ? `<span class="item-meta" style="opacity:0.5; font-size:0.8em; margin-left:auto; padding-right:var(--space-s)">${escapeHtml(dir.context)}/</span>`
                    : '';
                html += `
                    <button class="browser-item directory-item" data-path="${dir.path.replace(/"/g, '&quot;')}">
                        <span class="item-icon">📁</span>
                        <span class="item-name">${escapedDirName}</span>
                        ${contextHtml}
                        <span class="item-action">→</span>
                    </button>`;
            });
            html += '</div>';
        }

        if (data.files.length > 0) {
            html += '<h3 class="section-header">Videos</h3><div class="browser-section">';
            data.files.forEach((file, index) => {
                const isSelected = selectedFiles.includes(file.path);
                const statusIcon = getStatusIcon(file);
                const escapedFileName = escapeHtml(file.name);
                html += `
                    <label class="browser-item browser-file ${isSelected ? 'selected' : ''}" data-has-subtitles="${file.has_subtitles}">
                        <input type="checkbox" class="item-checkbox" id="search-file-${index}" value="${file.path.replace(/"/g, '&quot;')}"
                               ${isSelected ? 'checked' : ''}
                               onchange="toggleFileSelection(this.value)">
                        ${statusIcon}
                        <span class="item-name">${escapedFileName}</span>
                    </label>`;
            });
            html += '</div>';
        }

        directoryList.innerHTML = html;
        updateSelectionStatus();
    } catch (err) {
        console.error('Search error:', err);
        directoryList.innerHTML = `<div style="color: var(--color-red); text-align:center; padding: var(--space-l);">Search failed: ${escapeHtml(err.message)}</div>`;
    }
}

function clearFileSearch() {
    const searchInput = document.getElementById('fileSearch');
    searchInput.value = '';
    filterBrowserItems('');
    searchInput.focus();
}

/* ============================================
   SETTINGS PERSISTENCE
   ============================================ */

function toggleRememberSettings() {
    const rememberCheckbox = document.getElementById('rememberSettings');

    if (rememberCheckbox.checked) {
        // Save current settings to localStorage
        saveCurrentSettings();
        showToast('info', 'Settings will be remembered');
    } else {
        // Clear saved settings from localStorage
        localStorage.removeItem('deepgramSettings');
        // Clear keyterms field immediately
        clearKeytermField();
        // Navigate back to /media directory
        browseDirectories('/media');
        showToast('info', 'Settings cleared - using defaults');
    }
}

function applyDefaultSettings() {
    // Reset language dropdown to default
    const languageSelect = document.getElementById('language');
    if (languageSelect) setTranscriptionLanguage(serverDefaults.default_language);

    // Reset checkboxes that should be unchecked by default
    const uncheckIds = [
        'enableTranscript', 'saveRawJson', 'numerals', 'fillerWords',
        'diarization', 'speakerLabels', 'dictation', 'redact', 'findReplace', 'multichannel',
        'sentiment', 'summarize', 'topics', 'intents', 'detectEntities', 'enableSearch'
    ];
    uncheckIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.checked = false;
    });

    // Set checkboxes that should be checked by default (best practices for subtitles)
    const checkIds = ['measurements', 'utterances', 'paragraphs', 'onlyFoldersWithVideos'];
    checkIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.checked = true;
    });

    setDefaultModel(serverDefaults.default_model);

    // Reset profanity filter checkbox to default (off)
    const profanityFilterReset = document.getElementById('profanityFilter');
    if (profanityFilterReset) profanityFilterReset.checked = false;

    // Reset slider to default
    const uttSplit = document.getElementById('uttSplit');
    if (uttSplit) {
        uttSplit.value = '0.8';
        const display = document.getElementById('uttSplitValue');
        if (display) display.textContent = '0.8s';
    }

    // Clear text inputs
    const clearIds = ['replaceTerms', 'searchTerms', 'requestTag'];
    clearIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = '';
    });

    // Uncheck remember settings
    const rememberCheckbox = document.getElementById('rememberSettings');
    if (rememberCheckbox) rememberCheckbox.checked = false;
}

function setDefaultModel(model) {
    const selectedModel = document.querySelector(`input[name="model"][value="${model}"]`);
    if (selectedModel) {
        selectedModel.checked = true;
        return;
    }

    const fallbackModel = document.querySelector('input[name="model"][value="nova-3"]');
    if (fallbackModel) fallbackModel.checked = true;
}

function saveCurrentSettings() {
    const settings = {
        language: document.getElementById('language')?.value,
        model: document.querySelector('input[name="model"]:checked')?.value,
        enableTranscript: document.getElementById('enableTranscript')?.checked,
        numerals: document.getElementById('numerals')?.checked,
        measurements: document.getElementById('measurements')?.checked,
        fillerWords: document.getElementById('fillerWords')?.checked,
        profanityFilter: document.getElementById('profanityFilter')?.checked ? 'on' : 'off',
        saveRawJson: document.getElementById('saveRawJson')?.checked,
        diarization: document.getElementById('diarization')?.checked,
        speakerLabels: document.getElementById('speakerLabels')?.checked,
        utterances: document.getElementById('utterances')?.checked,
        paragraphs: document.getElementById('paragraphs')?.checked,
        onlyFoldersWithVideos: document.getElementById('onlyFoldersWithVideos')?.checked,
        autoClearFiles: document.getElementById('autoClearFiles')?.checked,
        rememberSettings: document.getElementById('rememberSettings')?.checked,
        currentPath: currentPath,
        keyterms: document.getElementById('keyTerms')?.value.trim() || '',
        // New Tier 1 features
        dictation: document.getElementById('dictation')?.checked,
        redact: document.getElementById('redact')?.checked,
        redactPci: document.getElementById('redactPci')?.checked,
        redactPii: document.getElementById('redactPii')?.checked,
        redactNumbers: document.getElementById('redactNumbers')?.checked,
        redactPhi: document.getElementById('redactPhi')?.checked,
        redactAggressiveNumbers: document.getElementById('redactAggressiveNumbers')?.checked,
        findReplace: document.getElementById('findReplace')?.checked,
        replaceTerms: document.getElementById('replaceTerms')?.value || '',
        multichannel: document.getElementById('multichannel')?.checked,
        uttSplit: document.getElementById('uttSplit')?.value || '0.8',
        // Tier 2: Audio Intelligence
        sentiment: document.getElementById('sentiment')?.checked,
        summarize: document.getElementById('summarize')?.checked,
        topics: document.getElementById('topics')?.checked,
        intents: document.getElementById('intents')?.checked,
        detectEntities: document.getElementById('detectEntities')?.checked,
        enableSearch: document.getElementById('enableSearch')?.checked,
        searchTerms: document.getElementById('searchTerms')?.value || '',
        // Tier 3: Operational
        requestTag: document.getElementById('requestTag')?.value || ''
    };

    localStorage.setItem('deepgramSettings', JSON.stringify(settings));
}

function loadSavedSettings() {
    const rememberCheckbox = document.getElementById('rememberSettings');
    const savedSettings = localStorage.getItem('deepgramSettings');

    if (savedSettings) {
        try {
            const settings = JSON.parse(savedSettings);

            // Apply saved settings
            if (settings.language) setTranscriptionLanguage(settings.language);
            if (settings.model) {
                const modelRadio = document.querySelector(`input[name="model"][value="${settings.model}"]`);
                if (modelRadio) modelRadio.checked = true;
            }
            if (settings.enableTranscript !== undefined) document.getElementById('enableTranscript').checked = settings.enableTranscript;
            if (settings.numerals !== undefined) document.getElementById('numerals').checked = settings.numerals;
            if (settings.measurements !== undefined) document.getElementById('measurements').checked = settings.measurements;
            if (settings.fillerWords !== undefined) document.getElementById('fillerWords').checked = settings.fillerWords;
            if (settings.saveRawJson !== undefined) document.getElementById('saveRawJson').checked = settings.saveRawJson;
            if (settings.diarization !== undefined) document.getElementById('diarization').checked = settings.diarization;
            if (settings.speakerLabels !== undefined) document.getElementById('speakerLabels').checked = settings.speakerLabels;
            if (settings.utterances !== undefined) document.getElementById('utterances').checked = settings.utterances;
            if (settings.paragraphs !== undefined) document.getElementById('paragraphs').checked = settings.paragraphs;

            // Tier 1 features
            if (settings.dictation !== undefined) {
                const el = document.getElementById('dictation');
                if (el) el.checked = settings.dictation;
            }
            if (settings.redact !== undefined) {
                const el = document.getElementById('redact');
                if (el) { el.checked = settings.redact; toggleRedactOptions(); }
            }
            if (settings.redactPci !== undefined) {
                const el = document.getElementById('redactPci');
                if (el) el.checked = settings.redactPci;
            }
            if (settings.redactPii !== undefined) {
                const el = document.getElementById('redactPii');
                if (el) el.checked = settings.redactPii;
            }
            if (settings.redactNumbers !== undefined) {
                const el = document.getElementById('redactNumbers');
                if (el) el.checked = settings.redactNumbers;
            }
            if (settings.redactPhi !== undefined) {
                const el = document.getElementById('redactPhi');
                if (el) el.checked = settings.redactPhi;
            }
            if (settings.redactAggressiveNumbers !== undefined) {
                const el = document.getElementById('redactAggressiveNumbers');
                if (el) el.checked = settings.redactAggressiveNumbers;
            }
            if (settings.findReplace !== undefined) {
                const el = document.getElementById('findReplace');
                if (el) { el.checked = settings.findReplace; toggleReplaceOptions(); }
            }
            if (settings.replaceTerms) {
                const el = document.getElementById('replaceTerms');
                if (el) el.value = settings.replaceTerms;
            }
            if (settings.multichannel !== undefined) {
                const el = document.getElementById('multichannel');
                if (el) el.checked = settings.multichannel;
            }
            if (settings.uttSplit) {
                const el = document.getElementById('uttSplit');
                if (el) {
                    el.value = settings.uttSplit;
                    const display = document.getElementById('uttSplitValue');
                    if (display) display.textContent = parseFloat(settings.uttSplit).toFixed(1) + 's';
                }
            }

            // Tier 2: Audio Intelligence
            if (settings.sentiment !== undefined) {
                const el = document.getElementById('sentiment');
                if (el) el.checked = settings.sentiment;
            }
            if (settings.summarize !== undefined) {
                const el = document.getElementById('summarize');
                if (el) el.checked = settings.summarize;
            }
            if (settings.topics !== undefined) {
                const el = document.getElementById('topics');
                if (el) el.checked = settings.topics;
            }
            if (settings.intents !== undefined) {
                const el = document.getElementById('intents');
                if (el) el.checked = settings.intents;
            }
            if (settings.detectEntities !== undefined) {
                const el = document.getElementById('detectEntities');
                if (el) el.checked = settings.detectEntities;
            }
            if (settings.enableSearch !== undefined) {
                const el = document.getElementById('enableSearch');
                if (el) { el.checked = settings.enableSearch; toggleSearchTerms(); }
            }
            if (settings.searchTerms) {
                const el = document.getElementById('searchTerms');
                if (el) el.value = settings.searchTerms;
            }

            // Tier 3: Operational
            if (settings.requestTag) {
                const el = document.getElementById('requestTag');
                if (el) el.value = settings.requestTag;
            }

            // Auto-lock JSON if any intelligence feature is enabled
            updateIntelligenceJsonLock();
            if (settings.onlyFoldersWithVideos !== undefined) {
                document.getElementById('onlyFoldersWithVideos').checked = settings.onlyFoldersWithVideos;
                onlyFoldersWithVideos = settings.onlyFoldersWithVideos;
            }
            if (settings.autoClearFiles !== undefined) {
                document.getElementById('autoClearFiles').checked = settings.autoClearFiles;
                localStorage.setItem('autoClearFiles', settings.autoClearFiles);
            }

            if (settings.profanityFilter !== undefined) {
                // Back-compat: old saved "tag"/"remove" values both mean "on".
                const profanityFilterEl = document.getElementById('profanityFilter');
                if (profanityFilterEl) {
                    profanityFilterEl.checked = !!settings.profanityFilter && settings.profanityFilter !== 'off';
                }
            }

            // Restore folder path (will be returned and used for initial navigation)
            let restoredPath = null;
            if (settings.currentPath) {
                currentPath = settings.currentPath;
                restoredPath = settings.currentPath;
            }

            // Restore keyterms
            if (settings.keyterms) {
                const keytermsInput = document.getElementById('keyTerms');
                if (keytermsInput) {
                    // Set flag to prevent input listener from triggering auto-save
                    if (keytermsInput._setAutoLoading) {
                        keytermsInput._setAutoLoading(true);
                    }

                    keytermsInput.value = settings.keyterms;

                    // Reset flag after a brief delay
                    setTimeout(() => {
                        if (keytermsInput._setAutoLoading) {
                            keytermsInput._setAutoLoading(false);
                        }
                    }, 100);

                    // Update label to show restored state
                    const keytermCount = settings.keyterms.split(',').filter(k => k.trim().length > 0).length;
                    const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
                    if (keyTermsLabel && keytermCount > 0) {
                        keyTermsLabel.textContent = `KEYTERMS (${keytermCount} restored from last session)`;
                        keyTermsLabel.style.color = 'var(--color-blue)';
                        keyTermsLabel.setAttribute('data-original-text', 'KEYTERMS');
                    }
                }
            }

            // Check the remember settings checkbox
            if (rememberCheckbox) rememberCheckbox.checked = true;

            // Return the restored path so it can be used for initial navigation
            return restoredPath;
        } catch (e) {
            console.error('Error loading saved settings:', e);
            localStorage.removeItem('deepgramSettings');
            applyDefaultSettings();
            return null;
        }
    }
    return null;
}

/* ============================================
   KEYTERMS AUTO-LOADING
   ============================================ */

function resetKeytermLabel() {
    const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
    if (keyTermsLabel) {
        const originalText = keyTermsLabel.getAttribute('data-original-text') || 'KEYTERMS';
        keyTermsLabel.textContent = originalText;
        keyTermsLabel.style.color = '';
    }
}

function clearKeytermField() {
    const keytermsInput = document.getElementById('keyTerms');
    if (keytermsInput) {
        keytermsInput.value = '';
    }
    resetKeytermLabel();
}

async function autoSaveKeyterms() {
    // Only auto-save if we have a selected file
    if (selectedFiles.length === 0) {
        return;
    }

    const keytermsInput = document.getElementById('keyTerms');
    const keyterms = keytermsInput?.value.trim();

    if (!keyterms) {
        return; // Don't save empty keyterms
    }

    const firstFile = selectedFiles[0];

    try {
        const response = await fetch('/api/keyterms/save', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: firstFile,
                keyterms: keyterms
            })
        });

        if (response.ok) {
            const data = await response.json();

            // Update label to show it was saved
            const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
            if (keyTermsLabel) {
                keyTermsLabel.textContent = `KEYTERMS (${data.keyterms_count} saved)`;
                keyTermsLabel.style.color = 'var(--color-green)';
                keyTermsLabel.setAttribute('data-original-text', 'KEYTERMS');
            }
        } else {
            const errorData = await response.json().catch(() => ({ error: 'Unknown error' }));
            console.error('Failed to auto-save keyterms:', response.status, errorData);
        }
    } catch (error) {
        console.error('Error auto-saving keyterms:', error);
    }
}

async function loadKeytermsForSelection() {
    // Only load if we have selected files
    if (selectedFiles.length === 0) {
        return;
    }

    // Clear existing keyterms first
    clearKeytermField();

    // Use the first selected file to determine which keyterms to load
    const firstFile = selectedFiles[0];

    try {
        const response = await fetch(`/api/keyterms/load?video_path=${encodeURIComponent(firstFile)}`);

        if (!response.ok) {
            updateGenerateKeytermButtonState();
            return;
        }

        const data = await response.json();

        if (data.keyterms && data.keyterms.length > 0) {
            // Populate the keyterms text box
            const keyTermsInput = document.getElementById('keyTerms');
            if (keyTermsInput) {
                // Set flag to prevent input listener from resetting label
                if (keyTermsInput._setAutoLoading) {
                    keyTermsInput._setAutoLoading(true);
                }

                // Join keyterms with commas
                keyTermsInput.value = data.keyterms.join(', ');

                // Reset flag after a brief delay
                setTimeout(() => {
                    if (keyTermsInput._setAutoLoading) {
                        keyTermsInput._setAutoLoading(false);
                    }
                }, 100);

                // Show persistent indicator that keyterms were auto-loaded
                const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
                if (keyTermsLabel) {
                    keyTermsLabel.textContent = `KEYTERMS (${data.count} auto-loaded)`;
                    keyTermsLabel.style.color = 'var(--color-green)';
                    // Store the original text for later reset
                    keyTermsLabel.setAttribute('data-original-text', 'KEYTERMS');
                }
            }
        }

        // Update button state after loading keyterms
        updateGenerateKeytermButtonState();
    } catch (error) {
        console.error('Failed to load keyterms:', error);
        // Silently fail - not critical
        updateGenerateKeytermButtonState();
    }
}

/* ============================================
   THEME MANAGEMENT
   ============================================ */

function initTheme() {
    const savedTheme = localStorage.getItem('theme') || 'dark';
    document.documentElement.setAttribute('data-theme', savedTheme);
    
    document.querySelectorAll('.theme-icon').forEach(icon => {
        icon.style.display = icon.classList.contains(`theme-icon-${savedTheme}`) ? 'block' : 'none';
    });
}

function toggleTheme() {
    const html = document.documentElement;
    const currentTheme = html.getAttribute('data-theme');
    const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
    
    html.setAttribute('data-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    
    // Update icon visibility
    document.querySelectorAll('.theme-icon').forEach(icon => {
        icon.style.display = icon.classList.contains(`theme-icon-${newTheme}`) ? 'block' : 'none';
    });
    
    // Announce to screen readers
    const message = `${newTheme.charAt(0).toUpperCase() + newTheme.slice(1)} mode enabled`;
    announceToScreenReader(message);
    
    showToast('info', `Switched to ${newTheme} mode`);
}

/* ============================================
   MULTI-LANGUAGE TOGGLE HANDLER
   ============================================ */

/* ============================================
   KEYTERM AVAILABILITY (LANGUAGE CHECK)
   ============================================ */

function updateKeytermAvailability() {
    const languageSelect = document.getElementById('language');
    const keytermsInput = document.getElementById('keyTerms');
    const generateBtn = document.getElementById('generateKeytermsBtn');
    const keytermsSection = document.querySelector('.config-section');

    if (!languageSelect || !keytermsInput) return;

    const selectedLanguage = languageSelect.value;
    const isMultiLanguage = selectedLanguage === 'multi';

    // Keyterms disabled only for multi-language (auto-detect keeps them enabled — audio might be English)
    const keytermAvailable = !isMultiLanguage;

    // Disable/enable keyterms elements with visual feedback
    keytermsInput.disabled = !keytermAvailable;
    keytermsInput.style.opacity = keytermAvailable ? '1' : '0.5';
    if (generateBtn) {
        generateBtn.disabled = !keytermAvailable;
        generateBtn.style.opacity = keytermAvailable ? '1' : '0.5';
    }

    // Show warning toast when switching to multi-language with existing keyterms
    if (isMultiLanguage && keytermsInput.value.trim()) {
        showToast('warning', 'Keyterm prompting is not available with multi-language mode');
    }

    // Update button state if keyterms are available
    if (keytermAvailable) {
        updateGenerateKeytermButtonState();
    }
}

/* ============================================
   NEW FEATURE TOGGLES
   ============================================ */

function toggleRedactOptions() {
    const redact = document.getElementById('redact');
    const options = document.getElementById('redactOptions');
    if (redact && options) {
        options.classList.toggle('hidden', !redact.checked);
        // Default PII checked when first enabling redaction
        if (redact.checked) {
            const pii = document.getElementById('redactPii');
            if (pii && !document.getElementById('redactPci')?.checked && !pii.checked && !document.getElementById('redactNumbers')?.checked) {
                pii.checked = true;
            }
        }
    }
}

function toggleReplaceOptions() {
    const findReplace = document.getElementById('findReplace');
    const options = document.getElementById('replaceOptions');
    if (findReplace && options) {
        options.classList.toggle('hidden', !findReplace.checked);
    }
}

function toggleUttSplit() {
    const utterances = document.getElementById('utterances');
    const options = document.getElementById('uttSplitOptions');
    if (utterances && options) {
        options.classList.toggle('hidden', !utterances.checked);
    }
}

function toggleSearchTerms() {
    const enableSearch = document.getElementById('enableSearch');
    const options = document.getElementById('searchTermsOptions');
    if (enableSearch && options) {
        options.classList.toggle('hidden', !enableSearch.checked);
    }
    updateIntelligenceJsonLock();
}

/* ============================================
   ENGINE SELECTION & CAPABILITY GATING (v3.0.0)
   ============================================ */

// Per-engine capability sets from /api/capabilities — the backend is the
// single source of truth; controls carry data-capability / data-engine tags.
let engineCapabilities = null;

function getSelectedEngine() {
    const radio = document.querySelector('input[name="engine"]:checked');
    return radio ? radio.value : 'deepgram';
}

async function loadEngineCapabilities() {
    try {
        const resp = await fetch('/api/capabilities');
        if (resp.ok) engineCapabilities = await resp.json();
    } catch (err) {
        console.error('Failed to load engine capabilities:', err);
    }
}

// Sync the UI to the server's configuration: disable engines the running
// image can't execute, preselect ASR_ENGINE, and reflect WHISPER_MODEL in
// the model picker (index.html's hardcoded defaults are only a JS-off
// fallback — the server is the source of truth).
function applyServerDefaults() {
    const caps = engineCapabilities;
    if (!caps) return;

    const UNAVAILABLE_ENGINE_HINTS = {
        whisper: 'Not installed in this image — deploy the -local images to transcribe locally',
        deepgram: 'DEEPGRAM_API_KEY is not set — add it to .env to use the cloud engine',
    };
    document.querySelectorAll('input[name="engine"]').forEach(radio => {
        const available = caps.engines?.[radio.value]?.available !== false;
        radio.disabled = !available;
        const segment = radio.closest('.engine-segment');
        if (segment) {
            segment.classList.toggle('engine-segment-unavailable', !available);
            if (!available) {
                segment.title = UNAVAILABLE_ENGINE_HINTS[radio.value]
                    || 'This engine is not available on this server';
            } else {
                segment.removeAttribute('title');
            }
        }
        // Never leave an unavailable engine selected (e.g. hardcoded default)
        if (!available && radio.checked) radio.checked = false;
    });

    const defaultEngine = caps.default_engine;
    if (defaultEngine && caps.engines?.[defaultEngine]?.available !== false) {
        const radio = document.querySelector(`input[name="engine"][value="${defaultEngine}"]`);
        if (radio) radio.checked = true;
    }
    if (!document.querySelector('input[name="engine"]:checked')) {
        const fallback = document.querySelector('input[name="engine"]:not(:disabled)');
        if (fallback) fallback.checked = true;
    }

    const modelSelect = document.getElementById('whisperModel');
    const defaultModel = caps.default_whisper_model;
    if (modelSelect && defaultModel &&
        Array.from(modelSelect.options).some(o => o.value === defaultModel)) {
        modelSelect.value = defaultModel;
    }
}

// Set #language through the catalog so a code the current engine/prefs hide
// falls back sensibly instead of leaving the dropdown blank.
function setTranscriptionLanguage(code) {
    if (window.SubgenLanguages) window.SubgenLanguages.selectTranscription(code);
    else document.getElementById('language').value = code;
}

function applyEngineGating(event) {
    const engine = getSelectedEngine();

    // Transcription language list follows the engine (Nova-3 vs Whisper
    // languages); only a user-initiated switch announces a fallback.
    if (window.SubgenLanguages) {
        window.SubgenLanguages.renderTranscription(engine, { notify: event instanceof Event });
    }
    const caps = engineCapabilities?.engines?.[engine]?.capabilities || null;

    // Capability-tagged controls: visible only when the active engine
    // declares the capability. If the capabilities fetch failed, fall back
    // to showing everything on deepgram and only the safe set on whisper.
    document.querySelectorAll('[data-capability]').forEach(el => {
        const supported = caps ? caps.includes(el.dataset.capability) : engine === 'deepgram';
        el.classList.toggle('hidden', !supported);
    });

    // Engine-exclusive controls (model pickers, raw JSON dump)
    document.querySelectorAll('[data-engine]').forEach(el => {
        el.classList.toggle('hidden', el.dataset.engine !== engine);
    });

    const isLocal = engine === 'whisper';
    document.getElementById('engineLimitationsNote')?.classList.toggle('hidden', !isLocal);
    document.getElementById('whisperModelGroup')?.classList.toggle('hidden', !isLocal);
    document.getElementById('keytermsEngineNote')?.classList.toggle('hidden', !isLocal);

    // Honest one-liner under the switch: what this choice actually means
    const caption = document.getElementById('engineCaption');
    if (caption) {
        caption.textContent = isLocal
            ? 'Whisper on this server · $0 · nothing leaves your machine'
            : `Deepgram Nova‑3 API · from $${DEEPGRAM_PRICING.monolingual}/min`;
    }

    // Re-apply checkbox-driven sub-option visibility for controls the gating
    // just re-showed (their state may have gone stale while hidden).
    if (!isLocal) {
        toggleRedactOptions();
        toggleUttSplit();
        toggleSearchTerms();
    }

    // Cost display depends on the engine (local = $0)
    calculateEstimatesAuto();
}

/* ============================================
   AUDIO INTELLIGENCE — LANGUAGE GATING & JSON LOCK
   ============================================ */

function updateIntelligenceAvailability() {
    const languageSelect = document.getElementById('language');
    const section = document.getElementById('intelligenceSection');
    if (!languageSelect || !section) return;

    const lang = languageSelect.value;
    // Intelligence available for English variants and auto-detect (might be English)
    const isEnglishLike = lang === 'en' || lang.startsWith('en-') || lang === 'auto';

    if (isEnglishLike) {
        section.classList.remove('intelligence-disabled');
    } else {
        section.classList.add('intelligence-disabled');
        // Uncheck all intelligence checkboxes when disabled
        ['sentiment', 'summarize', 'topics', 'intents', 'detectEntities', 'enableSearch'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.checked = false;
        });
        // Hide search terms
        const searchOpts = document.getElementById('searchTermsOptions');
        if (searchOpts) searchOpts.classList.add('hidden');
    }

    updateIntelligenceJsonLock();
}

function updateIntelligenceJsonLock() {
    const intelligenceIds = ['sentiment', 'summarize', 'topics', 'intents', 'detectEntities', 'enableSearch'];
    const anyIntelligence = intelligenceIds.some(id => document.getElementById(id)?.checked);
    const saveRawJson = document.getElementById('saveRawJson');

    if (!saveRawJson) return;

    if (anyIntelligence) {
        // Auto-enable and lock Raw JSON
        if (!saveRawJson.checked) {
            saveRawJson.checked = true;
            showToast('info', 'Raw JSON auto-enabled for intelligence output');
        }
        saveRawJson.disabled = true;
        saveRawJson.closest('.checkbox-label').style.opacity = '0.6';
    } else {
        // Unlock for manual toggle
        saveRawJson.disabled = false;
        saveRawJson.closest('.checkbox-label').style.opacity = '1';
    }
}

// Attach intelligence JSON lock to all intelligence checkboxes
document.addEventListener('DOMContentLoaded', function() {
    ['sentiment', 'summarize', 'topics', 'intents', 'detectEntities'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('change', updateIntelligenceJsonLock);
    });

    // Initialize utterance split visibility
    toggleUttSplit();

    // Initialize intelligence availability
    updateIntelligenceAvailability();
});

/* ============================================
   KEYBOARD SHORTCUTS
   ============================================ */

function setupKeyboardShortcuts() {
    document.addEventListener('keydown', (e) => {
        // Ctrl/Cmd + A: Select All
        if ((e.ctrlKey || e.metaKey) && e.key === 'a' && !e.target.matches('input, textarea, select')) {
            e.preventDefault();
            selectAll();
        }
        
        // Escape: Clear selection
        if (e.key === 'Escape') {
            selectNone();
        }
        
        // Enter: Start transcription if files selected
        if (e.key === 'Enter' && selectedFiles.length > 0 && !e.target.matches('input, textarea, select')) {
            submitBatch();
        }
        
        // Ctrl/Cmd + T: Toggle theme
        if ((e.ctrlKey || e.metaKey) && e.key === 't') {
            e.preventDefault();
            toggleTheme();
        }
    });
}

/* ============================================
   TOAST NOTIFICATIONS
   ============================================ */

// Track the generating toast so we can remove it when done
let generatingToast = null;

function showToast(type, message, options = {}) {
    // Remove any existing toasts
    document.querySelectorAll('.toast').forEach(t => t.remove());

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;

    const dismiss = () => {
        toast.classList.remove('show');
        setTimeout(() => toast.remove(), 300);
    };

    // Errors get a close button; all toasts are click-to-dismiss
    const closeBtn = type === 'error' ? '<button class="toast-close" aria-label="Dismiss">&times;</button>' : '';
    toast.innerHTML = `<span class="toast-message">${escapeHtml(message)}</span>${closeBtn}`;
    toast.addEventListener('click', dismiss);

    document.body.appendChild(toast);

    setTimeout(() => {
        toast.classList.add('show');
    }, 10);

    // Auto-dismiss: 3s for info/success, 8s for errors
    if (!options.persist) {
        const delay = type === 'error' ? 8000 : 3000;
        setTimeout(dismiss, delay);
    }

    return toast;
}

// Overwrite dialog — returns Promise resolving to 'overwrite', 'skip', or 'cancel'
function showOverwriteDialog(filesWithSubtitles, totalFiles) {
    return new Promise(resolve => {
        const allHaveSubs = filesWithSubtitles === totalFiles;
        const fileText = filesWithSubtitles === 1 ? 'file already has' : 'files already have';

        const overlay = document.createElement('div');
        overlay.className = 'dialog-overlay';
        overlay.innerHTML = `
            <div class="dialog-box">
                <div class="dialog-title">Existing Subtitles</div>
                <div class="dialog-message">
                    ${filesWithSubtitles} of ${totalFiles} selected ${fileText} subtitles.
                </div>
                <div class="dialog-actions">
                    <button class="btn-primary" data-action="overwrite">Overwrite All</button>
                    ${!allHaveSubs ? '<button class="btn-secondary" data-action="skip">Skip Existing</button>' : ''}
                    <button class="btn-link" data-action="cancel">Cancel</button>
                </div>
            </div>
        `;

        function cleanup(action) {
            overlay.classList.remove('show');
            setTimeout(() => overlay.remove(), 200);
            document.removeEventListener('keydown', onKey);
            resolve(action);
        }

        function onKey(e) {
            if (e.key === 'Escape') cleanup('cancel');
        }

        // Backdrop click dismisses
        overlay.addEventListener('click', e => {
            if (e.target === overlay) cleanup('cancel');
        });

        // Button clicks
        overlay.querySelectorAll('[data-action]').forEach(btn => {
            btn.addEventListener('click', () => cleanup(btn.dataset.action));
        });

        document.addEventListener('keydown', onKey);
        document.body.appendChild(overlay);

        // Trigger transition
        requestAnimationFrame(() => overlay.classList.add('show'));
    });
}

// Update unified status display
function updateUnifiedStatus(text, showProgress = false, progressPercent = 0) {
    const statusText = document.getElementById('statusText');
    const statusProgress = document.getElementById('statusProgress');
    const progressFill = document.getElementById('progressFill');
    const progressLabel = document.getElementById('progressLabel');

    if (statusText) statusText.textContent = text;

    if (showProgress) {
        if (statusProgress) statusProgress.style.display = 'flex';
        if (progressFill) progressFill.style.width = progressPercent + '%';
        if (progressLabel) progressLabel.textContent = Math.round(progressPercent) + '%';
    } else {
        if (statusProgress) statusProgress.style.display = 'none';
    }
}

function clearStatusTextAction() {
    const statusText = document.getElementById('statusText');
    if (!statusText) return;
    statusText.style.cursor = '';
    statusText.onclick = null;
}

function setStatusTextAction(handler) {
    const statusText = document.getElementById('statusText');
    if (!statusText) return;
    statusText.style.cursor = 'pointer';
    statusText.onclick = handler;
}

/* ============================================
   SCREEN READER SUPPORT
   ============================================ */

function announceToScreenReader(message) {
    const announcer = document.getElementById('status-announcer');
    announcer.textContent = message;
    
    setTimeout(() => {
        announcer.textContent = '';
    }, 1000);
}

/* ============================================
   UTILITY FUNCTIONS
   ============================================ */

function showStatus(elementId, message, type = 'info') {
    const el = document.getElementById(elementId);
    el.textContent = message;
    el.className = `status ${type}`;
    el.style.display = 'block';
}

function toggleTranscriptOptions() {
    const checkbox = document.getElementById('enableTranscript');
    const options = document.getElementById('transcriptOptions');
    options.style.display = checkbox.checked ? 'block' : 'none';
}

// Remember each collapsible section's open/closed state across reloads (localStorage).
// No saved value → the HTML default (collapsed) is kept, so first visit stays clean.
function initCollapsibleSections() {
    const PREFIX = 'subgen.collapse.';
    let store;
    try { store = window.localStorage; } catch (e) { store = null; }  // private mode / disabled
    document.querySelectorAll('details.collapse-section[data-collapse-key]').forEach(function (d) {
        const key = PREFIX + d.getAttribute('data-collapse-key');
        if (store) {
            const saved = store.getItem(key);
            if (saved === 'open') d.open = true;
            else if (saved === 'closed') d.open = false;
        }
        d.addEventListener('toggle', function () {
            if (!store) return;
            try { store.setItem(key, d.open ? 'open' : 'closed'); } catch (e) {}
        });
    });
}

function toggleGearPopover() {
    const popover = document.getElementById('gearPopover');
    popover.classList.toggle('hidden');
    const btn = document.getElementById('gearBtn');
    if (btn) btn.setAttribute('aria-expanded', String(!popover.classList.contains('hidden')));
}

function toggleAiConfig() {
    const panel = document.getElementById('aiConfigPanel');
    panel.classList.toggle('hidden');
    const btn = document.getElementById('aiConfigToggleBtn');
    if (btn) btn.setAttribute('aria-expanded', String(!panel.classList.contains('hidden')));
}

// Cloud LLM roster injected by index.html from core/llm_providers.MODEL_SPECS —
// the backend is the single source of truth for model ids, labels, and order.
function llmModelsFor(provider) {
    return (window.LLM_MODELS && window.LLM_MODELS[provider]) || [];
}

// Ollama picker controller for the keyterm panel (web/static/ollama.js)
let keytermOllama = null;

// Provider/model/host the keyterm panel currently points at
function keytermProviderModel() {
    const provider = document.getElementById('llmProvider')?.value || 'anthropic';
    if (provider === 'ollama' && keytermOllama) {
        return { provider, model: keytermOllama.model(), ollama_host: keytermOllama.host() };
    }
    const model = document.getElementById('llmModel')?.value || llmModelsFor(provider)[0]?.id;
    return { provider, model, ollama_host: null };
}

function updateAiModelDisplay() {
    const modelSelect = document.getElementById('llmModel');
    const display = document.getElementById('aiModelDisplay');
    if (!modelSelect || !display) return;
    const pm = keytermProviderModel();
    if (pm.provider === 'ollama') {
        display.textContent = 'Ollama (' + (pm.model || 'pick a model') + ')';
        return;
    }
    const selectedOption = modelSelect.options[modelSelect.selectedIndex];
    // Extract just the model name (before the parenthetical)
    display.textContent = selectedOption ? selectedOption.text.split(' (')[0] : '';
}

// Close popovers on outside click
document.addEventListener('click', function(e) {
    // Gear popover
    const popover = document.getElementById('gearPopover');
    const gearBtn = document.querySelector('.gear-btn');
    if (popover && !popover.classList.contains('hidden') &&
        !popover.contains(e.target) && !gearBtn.contains(e.target)) {
        popover.classList.add('hidden');
    }

    // AI config panel
    const aiPanel = document.getElementById('aiConfigPanel');
    const aiToggle = document.querySelector('.ai-config-toggle');
    if (aiPanel && !aiPanel.classList.contains('hidden') &&
        !aiPanel.contains(e.target) && aiToggle && !aiToggle.contains(e.target)) {
        aiPanel.classList.add('hidden');
    }
});

/* ============================================
   FILE SELECTION
   ============================================ */

function updateSelectionStatus() {
    const count = selectedFiles.length;
    const submitBtn = document.getElementById('submitBtn');

    if (count > 0) {
        // Always enable Transcribe when files are selected — overwrite is decided at submission
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = 'Transcribe';
        }
        announceToScreenReader(`${count} file${count > 1 ? 's' : ''} selected`);
        calculateEstimatesAuto();
    } else {
        if (submitBtn) {
            submitBtn.disabled = true;
            submitBtn.textContent = 'Transcribe';
            submitBtn.classList.remove('completed');
        }
        // Show 0 cost estimate when no files selected
        updateUnifiedStatus('0 files • 0:00 • $0.00', false);
    }
}

// Group B: Select All in Current Folder
function selectAllInFolder() {
    selectedFiles = [];
    currentFolder = currentPath; // Lock to current folder
    // Skip disabled checkboxes (completed files in scan view)
    document.querySelectorAll('.browser-file:not([style*="display: none"]):not(.scan-completed) input[type="checkbox"]:not(:disabled)').forEach(cb => {
        cb.checked = true;
        const filePath = cb.value;
        if (!selectedFiles.includes(filePath)) {
            selectedFiles.push(filePath);
        }
        cb.closest('.browser-file').classList.add('selected');
    });
    updateSelectionStatus();
    if (selectedFiles.length > 0) {
        const fileText = selectedFiles.length === 1 ? 'file' : 'files';
        showToast('success', `Selected ${selectedFiles.length} ${fileText}`);
        // Auto-load keyterms for the first selected file
        loadKeytermsForSelection();
    }
}

// Legacy function for backward compatibility
function selectAll() {
    selectAllInFolder();
}

function selectNone() {
    selectedFiles = [];
    currentFolder = currentPath; // Reset folder scope
    document.querySelectorAll('.browser-file input[type="checkbox"]').forEach(cb => {
        cb.checked = false;
        cb.closest('.browser-file').classList.remove('selected');
    });
    // Clear keyterms when clearing selection
    clearKeytermField();
    updateSelectionStatus();
    // showToast('info', 'Selection cleared'); // Disabled
}

function clearSelection() {
    selectNone();
}

/* ============================================
   COST ESTIMATION
   ============================================ */

function calculateEstimatesAuto() {
    if (selectedFiles.length === 0) {
        updateUnifiedStatus('', false);
        return;
    }

    // Debounce: collapse rapid toggles (e.g. Select All) into one request
    if (estimateDebounceTimer) clearTimeout(estimateDebounceTimer);

    // For large selections, show instant rough estimate immediately
    if (selectedFiles.length > CHUNK_SIZE) {
        const rate = getSelectedEngine() === 'whisper' ? 0 : deepgramRate();
        const roughCost = (selectedFiles.length * AVG_DURATION / 60) * rate;
        const roughDuration = selectedFiles.length * AVG_DURATION;
        const fileText = selectedFiles.length === 1 ? 'file' : 'files';
        const costStr = roughCost < 0.01 ? roughCost.toFixed(4) : roughCost.toFixed(2);
        updateUnifiedStatus(`~${selectedFiles.length} ${fileText} • ~${formatDurationGlobal(roughDuration)} • ~$${costStr} (estimating...)`, false);
    }

    estimateDebounceTimer = setTimeout(() => _calculateEstimatesDebounced(), 500);
}

async function _calculateEstimatesDebounced() {
    if (selectedFiles.length === 0) return;

    try {
        const response = await fetch('/api/estimate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(estimateRequestBody(selectedFiles))
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }

        const data = await response.json();

        // Add LLM keyterm cost if applicable
        let llmCost = 0;
        const keytermField = document.getElementById('keyTerms');
        if (keytermField && keytermField.value.trim()) {
            llmCost = await estimateLLMCostForBatch(selectedFiles);
        }

        data.llm_cost = llmCost;
        data.total_cost = data.estimated_cost_usd + llmCost;

        displayEstimates(data);

    } catch (error) {
        console.error('Estimate error:', error);
        updateUnifiedStatus('', false);
    }
}

// Global duration formatter (used by estimates and chunk prompts)
function formatDurationGlobal(seconds) {
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    if (h > 0) {
        return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }
    return `${m}:${String(s).padStart(2, '0')}`;
}

function displayEstimates(data) {
    const fileText = data.total_files === 1 ? 'file' : 'files';
    const totalCost = data.total_cost !== undefined ? data.total_cost : data.estimated_cost_usd;
    const costStr = totalCost < 0.01 ? totalCost.toFixed(4) : totalCost.toFixed(2);
    const statusText = `${data.total_files} ${fileText} • ${formatDurationGlobal(data.total_duration_seconds)} • $${costStr}`;
    updateUnifiedStatus(statusText, false);
}

async function estimateLLMCostForBatch(files) {
    const { provider, model, ollama_host } = keytermProviderModel();
    if (provider === 'ollama') return 0; // local models are free

    try {
        // For >10 files, estimate just the first file and extrapolate
        const sampleFiles = files.length > 10 ? [files[0]] : files;

        const costPromises = sampleFiles.map(async (file) => {
            try {
                const response = await fetch('/api/keyterms/generate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        video_path: file,
                        provider: provider,
                        model: model,
                        ollama_host: ollama_host,
                        estimate_only: true
                    })
                });

                if (!response.ok) return 0;

                const data = await response.json();
                return data.estimated_cost || 0;
            } catch (error) {
                console.error(`Failed to estimate LLM cost for ${file}:`, error);
                return 0;
            }
        });

        const costs = await Promise.all(costPromises);
        const sampleTotal = costs.reduce((sum, cost) => sum + cost, 0);

        // Extrapolate for larger batches
        if (files.length > 10 && sampleFiles.length > 0) {
            const avgCostPerFile = sampleTotal / sampleFiles.length;
            return avgCostPerFile * files.length;
        }
        return sampleTotal;
    } catch (error) {
        console.error('Failed to estimate LLM costs:', error);
        return 0;
    }
}

/* ============================================
   BATCH SUBMISSION
   ============================================ */

async function submitBatch() {
    const selectedFilesList = [...selectedFiles];

    if (selectedFilesList.length === 0) {
        showToast('warning', 'Please select at least one file');
        return;
    }
    
    // Check if any selected files already have subtitles — prompt via dialog
    const filesWithSubtitles = Array.from(
        document.querySelectorAll('.browser-file input[type="checkbox"]:checked')
    ).filter(cb => {
        const fileItem = cb.closest('.browser-file');
        const statusIndicator = fileItem.querySelector('.item-status[data-status="complete"]');
        return statusIndicator !== null;
    }).length;

    let forceRegenerate = false;
    if (filesWithSubtitles > 0) {
        const action = await showOverwriteDialog(filesWithSubtitles, selectedFilesList.length);
        if (action === 'cancel') return;
        if (action === 'overwrite') forceRegenerate = true;
    }

    const modelRadio = document.querySelector('input[name="model"]:checked');
    const model = modelRadio ? modelRadio.value : 'nova-3';
    let language = document.getElementById('language').value;
    let detectLanguage = false;

    // Handle special language dropdown values
    if (language === 'auto') {
        detectLanguage = true;
        language = 'en'; // Deepgram ignores language when detect_language=true, but needs a value
    }
    // "multi" is sent as-is — Deepgram uses language="multi" for code-switching

    // Get profanity filter value from the on/off checkbox (string contract: "on"/"off")
    const profanityFilter = document.getElementById('profanityFilter')?.checked ? 'on' : 'off';

    const enableTranscript = document.getElementById('enableTranscript').checked;
    const saveRawJson = document.getElementById('saveRawJson').checked;

    // Nova-3 Quality Enhancement parameters
    const numerals = document.getElementById('numerals')?.checked || false;
    // NOTE: fillerWords checkbox is now "Remove filler words" so we need to reverse the logic
    const removeFillerWords = document.getElementById('fillerWords')?.checked || false;
    const fillerWords = !removeFillerWords; // Backend expects true to INCLUDE them
    const measurements = document.getElementById('measurements')?.checked || false;

    // Advanced Transcript Features
    const diarization = document.getElementById('diarization')?.checked || false;
    const speakerLabels = document.getElementById('speakerLabels')?.checked || false;
    const utterances = document.getElementById('utterances')?.checked || false;
    const paragraphs = document.getElementById('paragraphs')?.checked || false;

    // Tier 1: New transcription features
    const dictation = document.getElementById('dictation')?.checked || false;
    const multichannel = document.getElementById('multichannel')?.checked || false;

    // Redaction: collect selected redact types
    const redactEnabled = document.getElementById('redact')?.checked || false;
    const redactTypes = [];
    if (redactEnabled) {
        if (document.getElementById('redactPci')?.checked) redactTypes.push('pci');
        if (document.getElementById('redactPii')?.checked) redactTypes.push('pii');
        if (document.getElementById('redactNumbers')?.checked) redactTypes.push('numbers');
        if (document.getElementById('redactPhi')?.checked) redactTypes.push('phi');
        if (document.getElementById('redactAggressiveNumbers')?.checked) redactTypes.push('aggressive_numbers');
    }

    // Find & replace
    const replaceEnabled = document.getElementById('findReplace')?.checked || false;
    const replaceTerms = [];
    if (replaceEnabled) {
        const replaceText = document.getElementById('replaceTerms')?.value.trim() || '';
        replaceText.split('\n').forEach(line => {
            const trimmed = line.trim();
            if (trimmed && trimmed.includes(':')) replaceTerms.push(trimmed);
        });
    }

    // Utterance split threshold (only when utterances enabled)
    let uttSplit = null;
    if (utterances) {
        const uttSplitSlider = document.getElementById('uttSplit');
        if (uttSplitSlider) {
            const val = parseFloat(uttSplitSlider.value);
            if (val !== 0.8) uttSplit = val; // Only send non-default
        }
    }

    // Tier 2: Audio Intelligence (English only)
    const sentiment = document.getElementById('sentiment')?.checked || false;
    const summarize = document.getElementById('summarize')?.checked || false;
    const topics = document.getElementById('topics')?.checked || false;
    const intents = document.getElementById('intents')?.checked || false;
    const detectEntities = document.getElementById('detectEntities')?.checked || false;
    const enableSearch = document.getElementById('enableSearch')?.checked || false;
    const searchTerms = [];
    if (enableSearch) {
        const searchText = document.getElementById('searchTerms')?.value.trim() || '';
        searchText.split(',').forEach(t => {
            const trimmed = t.trim();
            if (trimmed) searchTerms.push(trimmed);
        });
    }

    // Tier 3: Request tag
    const tag = document.getElementById('requestTag')?.value.trim() || '';

    // ASR engine selection (v3.0.0)
    const engine = getSelectedEngine();

    // Deepgram-only extras must be DROPPED here, not just hidden by the
    // gating: saved preferences can restore checkbox state for controls the
    // engine switch hid, and the worker would silently produce nothing.
    const engineCaps = engineCapabilities?.engines?.[engine]?.capabilities;
    const supportsIntelligence = engineCaps
        ? engineCaps.includes('audio_intelligence')
        : engine === 'deepgram';

    const requestBody = {
        files: selectedFilesList,
        model: model,
        language: language,
        engine: engine,
        profanity_filter: profanityFilter,
        force_regenerate: forceRegenerate,
        save_raw_json: engine === 'deepgram' ? saveRawJson : false,
        numerals: numerals,
        filler_words: fillerWords,
        detect_language: detectLanguage,
        measurements: measurements,
        diarization: diarization,
        utterances: utterances,
        paragraphs: paragraphs,
        dictation: dictation,
        multichannel: multichannel
    };

    // Conditional fields (only send when active)
    if (engine === 'whisper') {
        requestBody.whisper_model = document.getElementById('whisperModel')?.value || 'small';
    }
    if (speakerLabels && diarization) requestBody.speaker_labels = true;
    if (redactTypes.length > 0) requestBody.redact = redactTypes;
    if (replaceTerms.length > 0) requestBody.replace = replaceTerms;
    if (uttSplit !== null) requestBody.utt_split = uttSplit;
    if (supportsIntelligence) {
        if (sentiment) requestBody.sentiment = true;
        if (summarize) requestBody.summarize = true;
        if (topics) requestBody.topics = true;
        if (intents) requestBody.intents = true;
        if (detectEntities) requestBody.detect_entities = true;
        if (searchTerms.length > 0) requestBody.search = searchTerms;
    }
    if (tag) requestBody.tag = tag;

    const keyTerms = document.getElementById('keyTerms').value.trim();
    if (keyTerms) {
        // Nova-3 supports keyterm prompting for all languages including multilingual
        requestBody.keyterms = keyTerms.split(',').map(t => t.trim()).filter(t => t.length > 0);
        // Auto-save keyterms whenever they are provided
        requestBody.auto_save_keyterms = true;
    }

    if (enableTranscript) {
        requestBody.enable_transcript = true;
    }

    // Save settings if "Remember my last settings" is enabled
    const rememberCheckbox = document.getElementById('rememberSettings');
    if (rememberCheckbox && rememberCheckbox.checked) {
        saveCurrentSettings();
    }

    // Route to chunked mode for large selections
    if (selectedFilesList.length > CHUNK_SIZE) {
        await startChunkedBatch(selectedFilesList, requestBody);
        return;
    }

    // Single batch mode (≤ CHUNK_SIZE files)
    const submitBtn = document.getElementById('submitBtn');
    submitBtn.disabled = true;
    submitBtn.classList.remove('completed');

    try {
        const response = await fetch('/api/submit', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(requestBody)
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }

        const data = await response.json();
        currentBatchId = data.batch_id;

        announceToScreenReader(`Processing ${data.enqueued} files`);

        // Show cancel button
        const cancelBtn = document.getElementById('cancelBtn');
        if (cancelBtn) cancelBtn.style.display = '';

        startJobMonitoring(currentBatchId, selectedFilesList.length);

    } catch (error) {
        console.error('Submit error:', error);
        showToast('error', `Failed to start: ${error.message}`);
        updateUnifiedStatus('Error starting batch', false);
        document.getElementById('submitBtn').disabled = false;
    }
}

/* ============================================
   CHUNKED BATCH PROCESSING
   ============================================ */

async function startChunkedBatch(allFiles, baseRequestBody) {
    // Split files into chunks
    chunkState.queue = [];
    for (let i = 0; i < allFiles.length; i += CHUNK_SIZE) {
        chunkState.queue.push(allFiles.slice(i, i + CHUNK_SIZE));
    }
    currentChunkIndex = 0;
    chunkResults = [];
    totalChunkCount = chunkState.queue.length;
    chunkTotalFiles = allFiles.length;

    // Store the base request body (without files) for reuse across chunks
    const { files, ...baseBody } = baseRequestBody;
    chunkState.baseBody = baseBody;

    // Get accurate estimate for the first chunk, extrapolate total
    const confirmed = await showBatchConfirmation(allFiles, chunkState.queue);
    if (!confirmed) return;

    // Start first chunk
    submitChunk(0);
}

async function showBatchConfirmation(allFiles, chunks) {
    let overlay;
    const confirmationPromise = new Promise((resolve) => {
        const firstChunkSize = chunks[0]?.length || 0;

        // Get accurate estimate for the first chunk
        let estimateHtml = '<div style="color: var(--text-tertiary); font-size: var(--font-caption);">Calculating exact cost...</div>';

        overlay = document.createElement('div');
        overlay.className = 'dialog-overlay';
        overlay.innerHTML = `
            <div class="dialog-box">
                <div class="dialog-title">Transcribe ${allFiles.length} Files</div>
                <div class="dialog-message">
                    <div id="confirmEstimate">${estimateHtml}</div>
                    <div style="margin-top: var(--space-s); color: var(--text-secondary); font-size: var(--font-caption);">
                        Processing in chunks of ${CHUNK_SIZE} (${chunks.length} chunks).<br>
                        You'll be prompted between each chunk to continue or stop.
                    </div>
                </div>
                <div class="dialog-actions">
                    <button class="btn-primary" data-action="start" disabled>Start First Chunk</button>
                    <button class="btn-link" data-action="cancel">Cancel</button>
                </div>
            </div>
        `;

        function cleanup(action) {
            overlay.classList.remove('show');
            setTimeout(() => overlay.remove(), 200);
            document.removeEventListener('keydown', onKey);
            resolve(action === 'start');
        }

        function onKey(e) {
            if (e.key === 'Escape') cleanup('cancel');
        }

        overlay.addEventListener('click', e => {
            if (e.target === overlay) cleanup('cancel');
        });

        overlay.querySelectorAll('[data-action]').forEach(btn => {
            btn.addEventListener('click', () => cleanup(btn.dataset.action));
        });

        document.addEventListener('keydown', onKey);
        document.body.appendChild(overlay);
        requestAnimationFrame(() => overlay.classList.add('show'));
    });

    fetchChunkEstimate(overlay, chunks, allFiles);
    return confirmationPromise;
}

async function fetchChunkEstimate(overlay, chunks, allFiles) {
    const firstChunkSize = chunks[0]?.length || 0;
    if (!overlay || firstChunkSize === 0) return;

    try {
        const response = await fetch('/api/estimate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(estimateRequestBody(chunks[0]))
        });

        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();
        chunkEstimateData = data;

        const chunkCost = data.estimated_cost_usd;
        const chunkDuration = data.total_duration_seconds;
        const totalCost = (chunkCost / firstChunkSize) * allFiles.length;
        const totalDuration = (chunkDuration / firstChunkSize) * allFiles.length;

        const confirmEl = overlay.querySelector('#confirmEstimate');
        if (confirmEl) {
            confirmEl.innerHTML = `
                <div style="margin-bottom: var(--space-xs);">
                    <strong>Total estimate:</strong> ${formatDurationGlobal(totalDuration)} • $${totalCost.toFixed(2)}
                </div>
                <div style="font-size: var(--font-caption); color: var(--text-secondary);">
                    First chunk: ${firstChunkSize} files • ~${formatDurationGlobal(chunkDuration)} • ~$${chunkCost.toFixed(2)}
                </div>
            `;
        }

        const startBtn = overlay.querySelector('[data-action="start"]');
        if (startBtn) startBtn.disabled = false;
    } catch (e) {
        console.error('Estimate for confirmation failed:', e);
        const roughCost = (allFiles.length * AVG_DURATION / 60) * (getSelectedEngine() === 'whisper' ? 0 : deepgramRate());
        const confirmEl = overlay.querySelector('#confirmEstimate');
        if (confirmEl) {
            confirmEl.innerHTML = `<div><strong>Estimated:</strong> ~$${roughCost.toFixed(2)} (rough estimate)</div>`;
        }
        const startBtn = overlay.querySelector('[data-action="start"]');
        if (startBtn) startBtn.disabled = false;
    }
}

async function submitChunk(index) {
    if (index >= chunkState.queue.length) {
        // All chunks complete
        showAllChunksComplete();
        return;
    }

    currentChunkIndex = index;
    const chunkFiles = chunkState.queue[index];
    const baseBody = chunkState.baseBody;

    // Build request body for this chunk
    const requestBody = { ...baseBody, files: chunkFiles };

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.classList.add('processing');
        submitBtn.textContent = `Chunk ${index + 1}/${totalChunkCount}`;
    }

    updateUnifiedStatus(`Starting chunk ${index + 1}/${totalChunkCount} (${chunkFiles.length} files)...`, true, 0);

    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) {
        cancelBtn.style.display = '';
        cancelBtn.onclick = cancelChunkedBatch;
    }

    // Save active chunk state for mid-chunk recovery
    saveActiveChunkState();

    try {
        const response = await fetch('/api/submit', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(requestBody)
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }

        const data = await response.json();
        currentBatchId = data.batch_id;

        // Update active chunk state with the batch ID
        saveActiveChunkState();

        announceToScreenReader(`Processing chunk ${index + 1} of ${totalChunkCount}: ${data.enqueued} files`);

        // Start monitoring this chunk — override the completion handler
        startChunkMonitoring(currentBatchId, chunkFiles.length);

    } catch (error) {
        console.error('Chunk submit error:', error);
        showToast('error', `Failed to start chunk: ${error.message}`);
        updateUnifiedStatus('Error starting chunk', false);
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.classList.remove('processing');
            submitBtn.textContent = 'Transcribe';
        }
        clearActiveChunkState();
    }
}

function startChunkMonitoring(batchId, fileCount) {
    if (pollInterval) clearInterval(pollInterval);

    pollCount = 0;
    currentMaxPolls = Math.max(200, fileCount * 20);

    pollInterval = setInterval(() => checkChunkStatus(batchId), 3000);
    checkChunkStatus(batchId);
}

function getTerminalBatchResults(data) {
    return Array.isArray(data?.data?.results) ? data.data.results : [];
}

function summarizeBatchResults(results) {
    return {
        processed: results.filter(r => r.status === 'ok').length,
        skipped: results.filter(r => r.status === 'skipped').length,
        failed: results.filter(r => r.status === 'error').length,
    };
}

function persistCompletedBatchResults(results) {
    const completedPaths = results
        .filter(r => r.status === 'ok' || r.status === 'skipped')
        .map(r => r.video)
        .filter(Boolean);

    if (completedPaths.length > 0) {
        addCompletedFiles(completedPaths);
        markRowsHaveSubtitles(completedPaths);
    }

    return completedPaths;
}

// Flip finished files' status dots now, without waiting for the delayed
// re-browse (which only runs when auto-clear is on).
function markRowsHaveSubtitles(paths) {
    const done = new Set(paths);
    document.querySelectorAll('#directoryList .browser-file .item-checkbox').forEach(cb => {
        if (!done.has(cb.value)) return;
        const row = cb.closest('.browser-file');
        row.setAttribute('data-has-subtitles', 'true');
        const dot = row.querySelector('.item-status');
        if (dot) dot.outerHTML = getStatusIcon({ has_subtitles: true });
    });
}

// Show sub-cent costs with enough precision to be non-zero ($0.0002, not $0.000)
function formatUsd(amount) {
    if (amount > 0 && amount < 0.01) return '$' + amount.toPrecision(2).replace(/0+$/, '');
    return '$' + amount.toFixed(amount < 1 ? 3 : 2);
}

async function checkChunkStatus(batchId) {
    try {
        pollCount++;

        if (pollCount > currentMaxPolls) {
            clearInterval(pollInterval);
            updateUnifiedStatus(`Chunk may be stuck — polling stopped. Click to retry.`, false);
            const statusText = document.getElementById('statusText');
            if (statusText) {
                statusText.style.cursor = 'pointer';
                statusText.onclick = () => {
                    pollCount = 0;
                    startChunkMonitoring(batchId, chunkState.queue[currentChunkIndex]?.length || CHUNK_SIZE);
                };
            }
            return;
        }

        const response = await fetch(`/api/job/${batchId}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();
        updateJobDisplay(data);

        // Check for terminal states
        if (data.state === 'SUCCESS' || data.state === 'FAILURE' || data.state === 'REVOKED' || data.state === 'TIMEOUT') {
            clearInterval(pollInterval);

            // Accumulate results
            const results = getTerminalBatchResults(data);
            const summary = summarizeBatchResults(results);
            const hasPartialSuccess = summary.processed + summary.skipped > 0;
            chunkResults.push({
                chunkIndex: currentChunkIndex,
                results: results,
                state: data.state
            });

            if (data.state === 'SUCCESS' || hasPartialSuccess) {
                persistCompletedBatchResults(results);
                // Update scan results view if visible
                if (isLibraryScanView) {
                    const scanData = loadLibraryScanData();
                    if (scanData) displaySavedScanResults(scanData);
                }

                updateGearMenuScanState();
            }

            // Clear active chunk state (chunk is done, about to show prompt)
            clearActiveChunkState();

            // Reset cancel button to default handler
            const cancelBtn = document.getElementById('cancelBtn');
            if (cancelBtn) {
                cancelBtn.style.display = 'none';
                cancelBtn.onclick = () => cancelJob();
            }

            // If cancelled/revoked/failed, stop the whole queue
            if (data.state === 'REVOKED' || data.state === 'TIMEOUT') {
                showToast('info', data.state === 'REVOKED' ? 'Chunk cancelled' : `Chunk ${data.state.toLowerCase()}`);
                stopChunkedBatch();
                return;
            }

            if (data.state === 'FAILURE' && !hasPartialSuccess) {
                const failedChild = data.children?.find(c => c.error);
                const errorMsg = failedChild?.error || 'Chunk failed';
                updateUnifiedStatus(`Chunk failed: ${errorMsg}`, false);
                showToast('error', errorMsg);
                stopChunkedBatch();
                return;
            }

            if (data.state === 'FAILURE') {
                updateUnifiedStatus(
                    `Chunk complete with errors: ${summary.processed} processed, ${summary.skipped} skipped, ${summary.failed} failed`,
                    false
                );
                showToast('error', `Chunk complete with errors (${summary.failed} failed)`);
            }

            // Show the auto-pause prompt for successful and mixed-result chunks
            showChunkCompletePrompt(currentChunkIndex, data);
        }

    } catch (error) {
        console.error('Chunk status check error:', error);
    }
}

function showChunkCompletePrompt(chunkIndex, chunkData) {
    const results = getTerminalBatchResults(chunkData);
    const { processed, skipped, failed } = summarizeBatchResults(results);

    // Calculate cumulative totals
    let totalProcessed = 0, totalSkipped = 0, totalFailed = 0;
    chunkResults.forEach(cr => {
        const r = cr.results || [];
        totalProcessed += r.filter(x => x.status === 'ok').length;
        totalSkipped += r.filter(x => x.status === 'skipped').length;
        totalFailed += r.filter(x => x.status === 'error').length;
    });

    const totalDone = totalProcessed + totalSkipped + totalFailed;
    const remainingFiles = chunkTotalFiles - totalDone;
    const remainingChunks = totalChunkCount - (chunkIndex + 1);
    const isLastChunk = remainingChunks === 0;

    // Estimate remaining cost/time
    let remainingCostStr = '';
    if (chunkEstimateData && !isLastChunk) {
        const costPerFile = chunkEstimateData.estimated_cost_usd / chunkEstimateData.total_files;
        const durationPerFile = chunkEstimateData.total_duration_seconds / chunkEstimateData.total_files;
        const remainingCost = costPerFile * remainingFiles;
        const remainingDuration = durationPerFile * remainingFiles;
        remainingCostStr = `${remainingFiles} files remaining • ~${formatDurationGlobal(remainingDuration)} • ~$${remainingCost.toFixed(2)}`;
    }

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) {
        submitBtn.classList.remove('processing');
        submitBtn.textContent = 'Transcribe';
    }

    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) cancelBtn.style.display = 'none';

    if (isLastChunk) {
        // All chunks done
        showAllChunksComplete();
        return;
    }

    const nextChunkSize = chunkState.queue[chunkIndex + 1]?.length || 0;
    const dialogTitle = failed > 0 ? `Chunk ${chunkIndex + 1}/${totalChunkCount} Complete With Errors` : `Chunk ${chunkIndex + 1}/${totalChunkCount} Complete`;

    const overlay = document.createElement('div');
    overlay.className = 'dialog-overlay';
    overlay.innerHTML = `
        <div class="dialog-box">
            <div class="dialog-title">${dialogTitle}</div>
            <div class="dialog-message">
                <div style="margin-bottom: var(--space-xs);">
                    This chunk: ${processed} processed, ${skipped} skipped, ${failed} failed
                </div>
                <div style="margin-bottom: var(--space-s);">
                    Overall: <strong>${totalDone}/${chunkTotalFiles}</strong> files done
                </div>
                ${remainingCostStr ? `<div style="font-size: var(--font-caption); color: var(--text-secondary);">${remainingCostStr}</div>` : ''}
            </div>
            <div class="dialog-actions">
                <button class="btn-primary" data-action="continue">Continue Next ${nextChunkSize}</button>
                <button class="btn-secondary" data-action="stop">Stop</button>
            </div>
        </div>
    `;

    function cleanup(action) {
        overlay.classList.remove('show');
        setTimeout(() => overlay.remove(), 200);
        document.removeEventListener('keydown', onKey);

        if (action === 'continue') {
            submitChunk(chunkIndex + 1);
        } else {
            stopChunkedBatch();
        }
    }

    function onKey(e) {
        if (e.key === 'Escape') cleanup('stop');
    }

    overlay.addEventListener('click', e => {
        if (e.target === overlay) cleanup('stop');
    });

    overlay.querySelectorAll('[data-action]').forEach(btn => {
        btn.addEventListener('click', () => cleanup(btn.dataset.action));
    });

    document.addEventListener('keydown', onKey);
    document.body.appendChild(overlay);
    requestAnimationFrame(() => overlay.classList.add('show'));
}

function showAllChunksComplete() {
    let totalProcessed = 0, totalSkipped = 0, totalFailed = 0;
    chunkResults.forEach(cr => {
        const r = cr.results || [];
        totalProcessed += r.filter(x => x.status === 'ok').length;
        totalSkipped += r.filter(x => x.status === 'skipped').length;
        totalFailed += r.filter(x => x.status === 'error').length;
    });

    clearActiveChunkState();

    updateUnifiedStatus(
        `All chunks complete: ${totalProcessed} processed, ${totalSkipped} skipped, ${totalFailed} failed`,
        false
    );
    showToast('success', 'All chunks complete!');
    announceToScreenReader('All batch chunks completed');

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) {
        submitBtn.classList.remove('processing');
        submitBtn.classList.add('completed');
        submitBtn.textContent = 'Done!';
        submitBtn.disabled = false;
    }

    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) cancelBtn.style.display = 'none';

    // Check if all scan files are done
    const scanData = loadLibraryScanData();
    if (scanData) {
        const remaining = getRemainingFiles(scanData);
        if (remaining.length === 0) {
            clearLibraryScanData();
        }
        updateGearMenuScanState();
    }

    // Reset after delay
    setTimeout(() => {
        if (submitBtn) {
            submitBtn.classList.remove('completed');
            submitBtn.textContent = 'Transcribe';
        }
        chunkState.queue = [];
        chunkState.baseBody = null;
        chunkResults = [];
        currentChunkIndex = 0;
        totalChunkCount = 0;
        chunkTotalFiles = 0;
        chunkEstimateData = null;

        // Refresh scan view if applicable
        if (isLibraryScanView) {
            const scanData = loadLibraryScanData();
            if (scanData) displaySavedScanResults(scanData);
        }
    }, 10000);
}

function stopChunkedBatch() {
    // Clear chunk queue, save progress, return to scan results
    clearActiveChunkState();

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.classList.remove('processing');
        submitBtn.textContent = 'Transcribe';
    }

    let totalProcessed = 0, totalSkipped = 0, totalFailed = 0;
    chunkResults.forEach(cr => {
        const r = cr.results || [];
        totalProcessed += r.filter(x => x.status === 'ok').length;
        totalSkipped += r.filter(x => x.status === 'skipped').length;
        totalFailed += r.filter(x => x.status === 'error').length;
    });

    const totalDone = totalProcessed + totalSkipped + totalFailed;
    const remaining = chunkTotalFiles - totalDone;

    updateUnifiedStatus(
        `Stopped after ${totalDone}/${chunkTotalFiles} files (${remaining} remaining)`,
        false
    );
    showToast('info', `Stopped. ${remaining} files remaining — resume anytime.`);

    // Reset chunk state
    chunkState.queue = [];
    chunkState.baseBody = null;
    chunkResults = [];
    currentChunkIndex = 0;
    totalChunkCount = 0;
    chunkTotalFiles = 0;
    chunkEstimateData = null;

    // Refresh scan view if applicable
    if (isLibraryScanView) {
        const scanData = loadLibraryScanData();
        if (scanData) displaySavedScanResults(scanData);
    }

    updateGearMenuScanState();
}

async function cancelChunkedBatch() {
    // Cancel the currently running chunk AND stop the entire queue
    if (currentBatchId) {
        try {
            await fetch(`/api/job/${currentBatchId}/cancel`, { method: 'POST' });
        } catch (e) {
            console.error('Cancel chunk error:', e);
        }
    }

    // Stop polling
    if (pollInterval) clearInterval(pollInterval);

    // Reset cancel button to default handler
    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) {
        cancelBtn.style.display = 'none';
        cancelBtn.onclick = () => cancelJob();
    }

    stopChunkedBatch();
}

/* ============================================
   JOB MONITORING
   ============================================ */

function startJobMonitoring(batchId, fileCount) {
    if (pollInterval) {
        clearInterval(pollInterval);
    }

    pollCount = 0;
    // Scale watchdog: at 25 files → max(200, 500) = 500 polls × 3s = 25 min
    currentMaxPolls = Math.max(200, (fileCount || 10) * 20);

    pollInterval = setInterval(() => checkJobStatus(batchId), 3000);
    checkJobStatus(batchId);
}

function retryStatusCheck() {
    if (currentBatchId) {
        pollCount = 0;
        startJobMonitoring(currentBatchId);
    }
}

async function checkJobStatus(batchId) {
    try {
        pollCount++;

        // Client-side polling watchdog: stop after currentMaxPolls polls
        if (pollCount > currentMaxPolls) {
            clearInterval(pollInterval);
            document.getElementById('submitBtn').disabled = false;
            updateUnifiedStatus('Job may be stuck — polling stopped after 10 minutes. Click to retry.', false);
            const statusText = document.getElementById('statusText');
            if (statusText) {
                statusText.style.cursor = 'pointer';
                statusText.onclick = retryStatusCheck;
            }
            announceToScreenReader('Polling stopped. Job may be stuck.');
            return;
        }

        const response = await fetch(`/api/job/${batchId}`);

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const data = await response.json();
        updateJobDisplay(data);

        if (data.state === 'SUCCESS' || data.state === 'FAILURE' || data.state === 'REVOKED' || data.state === 'TIMEOUT') {
            clearInterval(pollInterval);
            document.getElementById('submitBtn').disabled = false;
            const results = getTerminalBatchResults(data);
            const summary = summarizeBatchResults(results);
            const hasPartialSuccess = summary.processed + summary.skipped > 0;

            if (data.state === 'SUCCESS') {
                persistCompletedBatchResults(results);

                updateUnifiedStatus(`Complete: ${summary.processed} processed, ${summary.skipped} skipped, ${summary.failed} failed`, false);
                showToast('success', 'Batch complete');
                announceToScreenReader('Batch processing completed');

                // After 10 seconds, reset button and optionally clear files
                setTimeout(() => {
                    const submitBtn = document.getElementById('submitBtn');
                    if (submitBtn) {
                        submitBtn.classList.remove('completed');
                        submitBtn.textContent = 'Transcribe';
                    }

                    // Check if auto-clear is enabled (default: true)
                    const autoClearEnabled = localStorage.getItem('autoClearFiles') !== 'false';
                    if (autoClearEnabled) {
                        // Clear file selections
                        selectNone();
                        // Refresh the current directory to show updated subtitle indicators
                        browseDirectories(currentPath);
                    }
                }, 10000);
            } else if (data.state === 'FAILURE' && hasPartialSuccess) {
                persistCompletedBatchResults(results);
                updateUnifiedStatus(
                    `Complete with errors: ${summary.processed} processed, ${summary.skipped} skipped, ${summary.failed} failed`,
                    false
                );
                showToast('error', `Batch complete with errors (${summary.failed} failed)`);
                announceToScreenReader('Batch processing completed with errors');
            } else if (data.state === 'FAILURE') {
                // Extract actual error message from children if available
                let errorMsg = 'Batch failed';
                if (data.children) {
                    const failedChild = data.children.find(c => c.error);
                    if (failedChild) {
                        errorMsg = `Failed: ${failedChild.error}`;
                    }
                } else if (data.data?.error) {
                    errorMsg = `Failed: ${data.data.error}`;
                }
                updateUnifiedStatus(errorMsg, false);
                showToast('error', errorMsg);
                announceToScreenReader('Batch processing failed');
            } else if (data.state === 'REVOKED') {
                updateUnifiedStatus('Cancelled', false);
                showToast('info', 'Job cancelled');
                announceToScreenReader('Job cancelled');
            } else if (data.state === 'TIMEOUT') {
                const elapsed = data.elapsed_seconds ? Math.round(data.elapsed_seconds / 60) : '?';
                updateUnifiedStatus(`Timed out after ${elapsed} min — some tasks may still be running. Click to re-check.`, false);
                const statusText = document.getElementById('statusText');
                if (statusText) {
                    statusText.style.cursor = 'pointer';
                    statusText.onclick = retryStatusCheck;
                }
                showToast('error', 'Batch timed out');
                announceToScreenReader('Batch processing timed out');
            }
        }

    } catch (error) {
        console.error('Status check error:', error);
    }
}

async function cancelJob() {
    if (!currentBatchId) return;

    if (!confirm('Are you sure you want to cancel this job?')) {
        return;
    }

    try {
        const response = await fetch(`/api/job/${currentBatchId}/cancel`, {
            method: 'POST'
        });

        if (response.ok) {
            showToast('info', 'Job cancelled');
            announceToScreenReader('Job cancelled');
            // Cancel button hide is handled by updateJobDisplay() on REVOKED state
        }
    } catch (error) {
        console.error('Cancel error:', error);
        showToast('error', 'Failed to cancel job');
    }
}

// Stage-to-label map for human-readable progress
const STAGE_LABELS = {
    'checking': 'Checking...',
    'extracting_audio': 'Extracting audio...',
    'transcribing': 'Transcribing...',
    'generating_srt': 'Generating subtitles...',
    'gap_filling': 'Filling subtitle gaps (Whisper)...',
    'polishing': 'Marking lyrics and scene cuts...',
    'saving_keyterms': 'Saving keyterms...',
    'generating_transcript': 'Generating transcript...',
    'saving_raw_json': 'Saving debug data...',
    'saving_intelligence': 'Saving intelligence...',
};

// Stage-to-progress map: estimated % through a single task
const STAGE_PROGRESS = {
    'checking': 5,
    'extracting_audio': 15,
    'transcribing': 50,
    'generating_srt': 85,
    'gap_filling': 88,
    'polishing': 89,
    'saving_keyterms': 90,
    'generating_transcript': 90,
    'saving_raw_json': 95,
    'saving_intelligence': 95,
};

function updateJobDisplay(data) {
    const submitBtn = document.getElementById('submitBtn');
    const cancelBtn = document.getElementById('cancelBtn');

    if (data.state === 'PENDING' || data.state === 'STARTED') {
        // Add pulsing animation to button and change text
        if (submitBtn) {
            submitBtn.classList.add('processing');
            submitBtn.classList.remove('completed');
            submitBtn.textContent = 'Processing';
        }
        if (cancelBtn) cancelBtn.style.display = '';

        // Show per-file progress with stage-level granularity
        if (data.children && data.children.length > 0) {
            const total = data.children.length;
            const completed = data.children.filter(c => c.state === 'SUCCESS').length;
            const failed = data.children.filter(c => c.state === 'FAILURE').length;
            const done = completed + failed;

            // Find the currently processing child
            const processing = data.children.find(c => c.state === 'PROGRESS' || c.state === 'STARTED');
            const stage = processing?.stage || '';
            // Whisper reports real per-file seconds; cloud jobs only have stage heuristics
            const filePercent = processing?.total_seconds > 0 && processing?.progress_seconds != null
                ? Math.min(99, Math.round(processing.progress_seconds / processing.total_seconds * 100))
                : null;
            const stagePercent = filePercent ?? (STAGE_PROGRESS[stage] || 0);
            const currentFile = processing?.current_file || processing?.filename || '';

            // Blend task-level and stage-level progress
            const perTaskSlice = 100 / total;
            const percent = Math.round((done / total * 100) + (stagePercent / 100 * perTaskSlice));

            // Build status message with stage label
            let stageLabel = STAGE_LABELS[stage] || '';
            if (filePercent !== null && stageLabel) {
                stageLabel = `${stageLabel.replace(/\.\.\.$/, '')} ${filePercent}%`;
            }
            let statusMsg;
            if (total === 1) {
                // Single file: just show stage and filename
                statusMsg = stageLabel && currentFile
                    ? `${stageLabel} — ${currentFile}`
                    : stageLabel || currentFile || 'Processing...';
            } else {
                // Multi-file: show counter, stage, and filename
                statusMsg = stageLabel && currentFile
                    ? `Processing ${done}/${total} — ${stageLabel} — ${currentFile}`
                    : currentFile
                        ? `Processing ${done}/${total}: ${currentFile}`
                        : `Processing ${done}/${total} files`;
            }

            updateUnifiedStatus(statusMsg, true, percent);
        }
    } else if (data.state === 'SUCCESS') {
        updateUnifiedStatus('Complete', false);
        if (cancelBtn) cancelBtn.style.display = 'none';
        // Remove pulsing animation and add completed state
        if (submitBtn) {
            submitBtn.classList.remove('processing');
            submitBtn.classList.add('completed');
            submitBtn.textContent = 'Done!';
        }
    } else if (data.state === 'FAILURE') {
        const results = getTerminalBatchResults(data);
        const { processed, skipped } = summarizeBatchResults(results);
        if (processed + skipped > 0) {
            updateUnifiedStatus('Complete with errors', false);
        } else {
            updateUnifiedStatus('Batch failed', false);
        }
        if (cancelBtn) cancelBtn.style.display = 'none';
        if (submitBtn) {
            submitBtn.classList.remove('processing');
            submitBtn.classList.remove('completed');
        }
    } else if (data.state === 'REVOKED') {
        if (cancelBtn) cancelBtn.style.display = 'none';
    } else if (data.state === 'TIMEOUT') {
        if (cancelBtn) cancelBtn.style.display = 'none';
        if (submitBtn) {
            submitBtn.classList.remove('processing');
            submitBtn.classList.remove('completed');
            submitBtn.textContent = 'Transcribe';
        }
    }
}

/* ============================================
   LIBRARY SCAN — PERSISTENT SCAN RESULTS
   ============================================ */

let libraryScanTaskId = null;
let libraryScanPollInterval = null;
let libraryScanPollCount = 0;
let isLibraryScanView = false;
const MAX_LIBRARY_SCAN_POLLS = 600; // 600 × 2s = 20 minutes
const ACTIVE_LIBRARY_SCAN_KEY = 'activeLibraryScanState';

// --- localStorage persistence for scan results ---

function saveLibraryScanData(data) {
    const scanData = {
        scanDate: new Date().toISOString(),
        totalScanned: data.total_scanned || 0,
        originalMissing: (data.missing_files || []).length,
        missingFiles: (data.missing_files || []).map(f => ({
            path: f.path,
            name: f.name,
            directory: f.directory
        })),
        completedFiles: [],
        taskId: libraryScanTaskId
    };
    localStorage.setItem('libraryScanData', JSON.stringify(scanData));
    return scanData;
}

function loadLibraryScanData() {
    try {
        const raw = localStorage.getItem('libraryScanData');
        if (!raw) return null;
        const data = JSON.parse(raw);
        if (data.scanDate) {
            const age = Date.now() - new Date(data.scanDate).getTime();
            if (age > 30 * 24 * 60 * 60 * 1000) {
                localStorage.removeItem('libraryScanData');
                return null;
            }
        }
        return data;
    } catch (e) {
        console.error('Failed to load scan data:', e);
        localStorage.removeItem('libraryScanData');
        return null;
    }
}

function saveActiveLibraryScanState(taskId) {
    localStorage.setItem(ACTIVE_LIBRARY_SCAN_KEY, JSON.stringify({
        taskId,
        startedAt: new Date().toISOString()
    }));
    updateGearMenuScanState();
}

function loadActiveLibraryScanState() {
    try {
        const raw = localStorage.getItem(ACTIVE_LIBRARY_SCAN_KEY);
        if (!raw) return null;
        const data = JSON.parse(raw);
        if (!data.taskId) {
            localStorage.removeItem(ACTIVE_LIBRARY_SCAN_KEY);
            return null;
        }
        if (data.startedAt) {
            const age = Date.now() - new Date(data.startedAt).getTime();
            if (age > 24 * 60 * 60 * 1000) {
                localStorage.removeItem(ACTIVE_LIBRARY_SCAN_KEY);
                return null;
            }
        }
        return data;
    } catch (e) {
        console.error('Failed to load active library scan state:', e);
        localStorage.removeItem(ACTIVE_LIBRARY_SCAN_KEY);
        return null;
    }
}

function clearActiveLibraryScanState() {
    localStorage.removeItem(ACTIVE_LIBRARY_SCAN_KEY);
    updateGearMenuScanState();
}

function clearLibraryScanData() {
    localStorage.removeItem('libraryScanData');
    localStorage.removeItem('activeChunkState');
    updateGearMenuScanState();
}

function addCompletedFiles(filePaths) {
    const scanData = loadLibraryScanData();
    if (!scanData) return;
    const completedSet = new Set(scanData.completedFiles);
    filePaths.forEach(p => completedSet.add(p));
    scanData.completedFiles = Array.from(completedSet);
    localStorage.setItem('libraryScanData', JSON.stringify(scanData));
}

function getScanAge(scanDate) {
    const diff = Date.now() - new Date(scanDate).getTime();
    const minutes = Math.floor(diff / 60000);
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
}

function getRemainingFiles(scanData) {
    if (!scanData) return [];
    const completedSet = new Set(scanData.completedFiles);
    return scanData.missingFiles.filter(f => !completedSet.has(f.path));
}

function toRelativeMediaPath(path) {
    if (!path) return '';
    if (path === '/media') return '';
    return path.startsWith('/media/') ? path.slice(7) : path;
}

function csvEscape(value) {
    const str = String(value || '');
    return /[",\n]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
}

function downloadTextFile(contents, filename, mimeType) {
    const blob = new Blob([contents], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function exportLibraryScanCsv() {
    const scanData = loadLibraryScanData();
    if (!scanData) {
        showToast('warning', 'No saved scan data found');
        return;
    }

    const rows = ['path,name,directory'];
    (scanData.missingFiles || []).forEach(file => {
        rows.push([
            toRelativeMediaPath(file.path),
            file.name || '',
            toRelativeMediaPath(file.directory)
        ].map(csvEscape).join(','));
    });

    const filename = `missing-subtitles-${new Date().toISOString().slice(0, 10)}.csv`;
    downloadTextFile(rows.join('\n'), filename, 'text/csv;charset=utf-8');
}

// --- Scan results keyword exclusion filter ---

let scanExcludeDebounceTimer = null;

function parseScanExcludeKeywords(raw) {
    if (!raw) return [];
    return raw.split(',').map(k => k.trim().toLowerCase()).filter(k => k.length > 0);
}

function applyScanExcludeFilter(rawKeywords) {
    const keywords = parseScanExcludeKeywords(rawKeywords);
    const fileItems = document.querySelectorAll('#directoryList .browser-file:not(.scan-completed)');
    let excludedCount = 0;

    fileItems.forEach(item => {
        if (keywords.length === 0) {
            item.style.display = '';
            return;
        }
        const name = (item.querySelector('.item-name')?.textContent || '').toLowerCase();
        const path = (item.querySelector('input[type="checkbox"]')?.value || '').toLowerCase();
        const matches = keywords.some(kw => name.includes(kw) || path.includes(kw));

        if (matches) {
            item.style.display = 'none';
            const cb = item.querySelector('input[type="checkbox"]');
            if (cb && cb.checked) {
                cb.checked = false;
                const idx = selectedFiles.indexOf(cb.value);
                if (idx !== -1) selectedFiles.splice(idx, 1);
                item.classList.remove('selected');
            }
            excludedCount++;
        } else {
            item.style.display = '';
        }
    });

    // Hide group headers where all sibling file items are hidden
    document.querySelectorAll('#directoryList .scan-group-header').forEach(header => {
        let allHidden = true;
        let sibling = header.nextElementSibling;
        while (sibling && !sibling.classList.contains('scan-group-header')) {
            if (sibling.classList.contains('browser-file') && !sibling.classList.contains('scan-completed')) {
                if (sibling.style.display !== 'none') {
                    allHidden = false;
                    break;
                }
            }
            sibling = sibling.nextElementSibling;
        }
        header.style.display = allHidden ? 'none' : '';
    });

    updateScanExcludeCount(excludedCount);
    updateSelectionStatus();
}

function updateScanExcludeCount(excludedCount) {
    const info = document.getElementById('scanExcludeInfo');
    if (!info) return;
    info.textContent = excludedCount > 0 ? ` (${excludedCount} excluded by filter)` : '';
}

function onScanExcludeInput(value) {
    clearTimeout(scanExcludeDebounceTimer);
    scanExcludeDebounceTimer = setTimeout(() => {
        const scanData = loadLibraryScanData();
        if (scanData) {
            scanData.excludeKeywords = value;
            localStorage.setItem('libraryScanData', JSON.stringify(scanData));
        }
        const clearBtn = document.getElementById('scanExcludeClear');
        if (clearBtn) clearBtn.style.display = value ? '' : 'none';
        applyScanExcludeFilter(value);
    }, 300);
}

function clearScanExcludeFilter() {
    const input = document.getElementById('scanExcludeInput');
    if (input) input.value = '';
    const scanData = loadLibraryScanData();
    if (scanData) {
        delete scanData.excludeKeywords;
        localStorage.setItem('libraryScanData', JSON.stringify(scanData));
    }
    const clearBtn = document.getElementById('scanExcludeClear');
    if (clearBtn) clearBtn.style.display = 'none';
    applyScanExcludeFilter('');
}

// --- Active chunk state persistence (mid-chunk recovery) ---

function saveActiveChunkState() {
    const state = {
        activeBatchId: currentBatchId,
        queue: chunkState.queue,
        baseBody: chunkState.baseBody,
        currentChunkIndex: currentChunkIndex,
        chunkResults: chunkResults,
        totalFiles: chunkTotalFiles,
        totalChunkCount: totalChunkCount,
        estimateData: chunkEstimateData
    };
    localStorage.setItem('activeChunkState', JSON.stringify(state));
}

function loadActiveChunkState() {
    try {
        const raw = localStorage.getItem('activeChunkState');
        if (!raw) return null;
        const data = JSON.parse(raw);
        const legacyQueueKey = ['chunk', 'Queue'].join('');
        const queue = Array.isArray(data.queue) ? data.queue : data[legacyQueueKey];
        return {
            ...data,
            queue: Array.isArray(queue) ? queue : [],
            baseBody: data.baseBody || null
        };
    } catch (e) {
        console.error('Failed to load active chunk state:', e);
        localStorage.removeItem('activeChunkState');
        return null;
    }
}

function clearActiveChunkState() {
    localStorage.removeItem('activeChunkState');
}

// --- Gear menu scan state ---

function updateGearMenuScanState() {
    const actionDiv = document.getElementById('gearScanAction');
    if (!actionDiv) return;

    const scanData = loadLibraryScanData();
    const activeChunk = loadActiveChunkState();
    const activeScan = loadActiveLibraryScanState();

    if (activeScan && activeScan.taskId) {
        const age = getScanAge(activeScan.startedAt || new Date().toISOString());
        actionDiv.innerHTML = `
            <button class="btn-secondary btn-full-width" onclick="reconnectLibraryScan()">
                Resume Active Scan
            </button>
            <div style="text-align: center; padding: var(--space-xs) 0; color: var(--text-tertiary); font-size: var(--font-caption);">
                scan started ${age}
            </div>
        `;
        return;
    }

    if (!scanData) {
        // No saved scan — default button
        actionDiv.innerHTML = `
            <button class="btn-secondary btn-full-width" onclick="startLibraryScan()">
                Find All Missing Subtitles
            </button>
        `;
        return;
    }

    const remaining = getRemainingFiles(scanData);
    const completed = scanData.completedFiles.length;
    const total = scanData.originalMissing;
    const age = getScanAge(scanData.scanDate);

    if (remaining.length === 0 && total > 0) {
        // All done
        actionDiv.innerHTML = `
            <div style="text-align: center; padding: var(--space-xs) 0; color: var(--color-green); font-size: var(--font-caption);">
                All caught up! (${total}/${total} transcribed)
            </div>
            <button class="btn-secondary btn-full-width" onclick="startLibraryScan()" style="margin-top: var(--space-xs);">
                New Scan
            </button>
            <button class="btn-link btn-full-width" onclick="clearLibraryScanData(); toggleGearPopover();" style="margin-top: var(--space-xs); font-size: var(--font-caption);">
                Clear Scan Data
            </button>
        `;
    } else if (remaining.length > 0) {
        // Has remaining files
        const activeLabel = activeChunk ? ' (chunk in progress)' : '';
        actionDiv.innerHTML = `
            <button class="btn-secondary btn-full-width" onclick="loadSavedScanResults()">
                Resume Scan (${remaining.length} remaining)
            </button>
            <div style="text-align: center; padding: var(--space-xs) 0; color: var(--text-tertiary); font-size: var(--font-caption);">
                ${completed}/${total} transcribed • scanned ${age}${activeLabel}
            </div>
            <button class="btn-link btn-full-width" onclick="startLibraryScan()" style="font-size: var(--font-caption);">
                New Scan
            </button>
            <button class="btn-link btn-full-width" onclick="clearLibraryScanData(); toggleGearPopover();" style="font-size: var(--font-caption);">
                Clear Scan Data
            </button>
        `;
    }
}

function reconnectLibraryScan(taskId = null) {
    const popover = document.getElementById('gearPopover');
    if (popover) popover.classList.add('hidden');

    const activeScan = loadActiveLibraryScanState();
    const resumeTaskId = taskId || activeScan?.taskId;
    if (!resumeTaskId) {
        showToast('warning', 'No active scan found');
        return;
    }

    libraryScanTaskId = resumeTaskId;
    libraryScanPollCount = 0;
    clearInterval(libraryScanPollInterval);
    clearStatusTextAction();
    updateUnifiedStatus('Reconnecting to active scan...', true, 0);

    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) {
        cancelBtn.style.display = '';
        cancelBtn.onclick = cancelLibraryScan;
    }

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) submitBtn.disabled = true;

    const directoryList = document.getElementById('directoryList');
    if (directoryList) {
        directoryList.innerHTML = '<div style="text-align:center; padding: var(--space-xl); color: var(--text-secondary);">Reconnecting to library scan...</div>';
    }

    libraryScanPollInterval = setInterval(() => pollLibraryScanStatus(resumeTaskId), 2000);
    pollLibraryScanStatus(resumeTaskId);
}

function loadSavedScanResults() {
    // Close gear popover
    const popover = document.getElementById('gearPopover');
    if (popover) popover.classList.add('hidden');

    const scanData = loadLibraryScanData();
    if (!scanData) {
        showToast('warning', 'No saved scan data found');
        return;
    }

    // Check for active chunk state (mid-chunk recovery)
    const activeChunk = loadActiveChunkState();
    if (activeChunk && activeChunk.activeBatchId) {
        // Reconnect to active batch
        currentBatchId = activeChunk.activeBatchId;
        chunkState.queue = activeChunk.queue;
        chunkState.baseBody = activeChunk.baseBody;
        currentChunkIndex = activeChunk.currentChunkIndex;
        chunkResults = activeChunk.chunkResults;
        chunkTotalFiles = activeChunk.totalFiles;
        totalChunkCount = activeChunk.totalChunkCount;
        chunkEstimateData = activeChunk.estimateData;

        // Show scan results with progress, then reconnect monitoring
        displaySavedScanResults(scanData);

        const chunkSize = chunkState.queue[currentChunkIndex]?.length || CHUNK_SIZE;
        updateUnifiedStatus(`Reconnecting to chunk ${currentChunkIndex + 1}/${totalChunkCount}...`, true, 0);
        const cancelBtn = document.getElementById('cancelBtn');
        if (cancelBtn) cancelBtn.style.display = '';
        startChunkMonitoring(currentBatchId, chunkSize);
        return;
    }

    displaySavedScanResults(scanData);
}

function displaySavedScanResults(scanData) {
    isLibraryScanView = true;
    libraryScanTaskId = scanData.taskId;

    // Hide the search bar and update footer — not relevant in scan results view
    const searchContainer = document.querySelector('.search-container');
    if (searchContainer) searchContainer.style.display = 'none';
    const footerToolbar = document.querySelector('.browser-toolbar-footer');
    if (footerToolbar) footerToolbar.style.display = 'none';

    const remaining = getRemainingFiles(scanData);
    const completed = scanData.completedFiles.length;
    const total = scanData.originalMissing;
    const age = getScanAge(scanData.scanDate);

    updateUnifiedStatus(
        `${remaining.length} of ${total} remaining (${completed} transcribed) • scanned ${age}`,
        false
    );

    const directoryList = document.getElementById('directoryList');
    let html = '';

    // Summary banner with inline Select All / Clear
    const savedKeywords = scanData.excludeKeywords || '';
    const escapedKeywords = savedKeywords.replace(/"/g, '&quot;');
    html += `<div class="scan-results-banner">
        <span><strong>${remaining.length}</strong> remaining of <strong>${total}</strong> missing (${completed} transcribed)<span id="scanExcludeInfo"></span></span>
        <span>
            <button class="btn-link scan-export-btn" onclick="exportLibraryScanCsv()">CSV</button> •
            <button class="btn-link" onclick="selectAllInFolder()">Select All</button> • <button class="btn-link" onclick="selectNone()">Clear</button>
        </span>
    </div>`;

    // Keyword exclusion filter
    html += `<div class="scan-exclude-row">
        <div class="scan-exclude-container">
            <input type="text" id="scanExcludeInput" class="search-input"
                   placeholder="Exclude keywords (comma-separated)..."
                   value="${escapedKeywords}"
                   oninput="onScanExcludeInput(this.value)">
            <button class="search-clear" id="scanExcludeClear"
                    onclick="clearScanExcludeFilter()"
                    style="display: ${savedKeywords ? '' : 'none'}">&times;</button>
        </div>
    </div>`;

    // Back to Browser button
    html += `<button class="browser-item directory-item" onclick="exitLibraryScanView()">
        <span class="item-icon">↩</span>
        <span class="item-name">Back to Browser</span>
    </button>`;

    if (remaining.length === 0) {
        html += `<div class="empty-state">
            <h3 class="empty-title">All caught up!</h3>
            <p class="empty-message">Every file from the scan has been transcribed.</p>
        </div>`;
        directoryList.innerHTML = html;
        clearLibraryScanData();
        const submitBtn = document.getElementById('submitBtn');
        if (submitBtn) submitBtn.disabled = true;
        return;
    }

    // Group remaining files by directory
    const completedSet = new Set(scanData.completedFiles);
    const groups = {};
    scanData.missingFiles.forEach(f => {
        const dir = f.directory;
        if (!groups[dir]) groups[dir] = [];
        groups[dir].push(f);
    });

    const sortedDirs = Object.keys(groups).sort((a, b) => a.localeCompare(b));

    html += '<div class="browser-section">';
    sortedDirs.forEach(dir => {
        const displayDir = dir.startsWith('/media/') ? dir.substring(7) : dir;
        const dirFiles = groups[dir];
        const hasRemaining = dirFiles.some(f => !completedSet.has(f.path));
        if (!hasRemaining) return; // Skip directories where all files are completed

        html += `<div class="scan-group-header">${escapeHtml(displayDir)}</div>`;

        dirFiles.forEach(file => {
            const escapedPath = file.path.replace(/"/g, '&quot;');
            const isCompleted = completedSet.has(file.path);
            const escapedFileName = escapeHtml(file.name);

            if (isCompleted) {
                html += `
                    <label class="browser-item browser-file scan-completed" data-has-subtitles="true">
                        <input type="checkbox" class="item-checkbox" value="${escapedPath}" disabled checked>
                        <span class="item-status" data-status="complete" title="Transcribed" aria-label="Transcribed"></span>
                        <span class="item-name" style="opacity: 0.5; text-decoration: line-through;">${escapedFileName}</span>
                    </label>
                `;
            } else {
                html += `
                    <label class="browser-item browser-file" data-has-subtitles="false">
                        <input type="checkbox" class="item-checkbox" value="${escapedPath}"
                               onchange="toggleFileSelection(this.value)">
                        <span class="item-status" data-status="missing" title="Missing subtitles" aria-label="Missing subtitles"></span>
                        <span class="item-name">${escapedFileName}</span>
                    </label>
                `;
            }
        });
    });
    html += '</div>';

    directoryList.innerHTML = html;

    // Apply persisted keyword exclusion filter
    if (scanData.excludeKeywords) {
        applyScanExcludeFilter(scanData.excludeKeywords);
    }

    // Reset selection
    selectedFiles = [];
    updateSelectionStatus();

    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) submitBtn.disabled = true;
}

function showLibraryScanDialog() {
    return new Promise(resolve => {
        const overlay = document.createElement('div');
        overlay.className = 'dialog-overlay';
        overlay.innerHTML = `
            <div class="dialog-box">
                <div class="dialog-title">Find Missing Subtitles</div>
                <div class="dialog-message">
                    This will scan your entire media library for files missing subtitles.
                    For large libraries, this may take several minutes.
                </div>
                <label class="checkbox-label" style="justify-content: center; margin-bottom: var(--space-m);">
                    <input type="checkbox" id="scanSkipEmbedded">
                    <span>Skip embedded subtitle check (faster, sidecar files only)</span>
                </label>
                <div class="dialog-actions">
                    <button class="btn-primary" data-action="scan">Scan Library</button>
                    <button class="btn-link" data-action="cancel">Cancel</button>
                </div>
            </div>
        `;

        function cleanup(action) {
            const skipEmbedded = overlay.querySelector('#scanSkipEmbedded')?.checked || false;
            overlay.classList.remove('show');
            setTimeout(() => overlay.remove(), 200);
            document.removeEventListener('keydown', onKey);
            resolve({ action, skipEmbedded });
        }

        function onKey(e) {
            if (e.key === 'Escape') cleanup('cancel');
        }

        overlay.addEventListener('click', e => {
            if (e.target === overlay) cleanup('cancel');
        });

        overlay.querySelectorAll('[data-action]').forEach(btn => {
            btn.addEventListener('click', () => cleanup(btn.dataset.action));
        });

        document.addEventListener('keydown', onKey);
        document.body.appendChild(overlay);
        requestAnimationFrame(() => overlay.classList.add('show'));
    });
}

async function startLibraryScan() {
    // Close gear popover
    const popover = document.getElementById('gearPopover');
    if (popover) popover.classList.add('hidden');

    // Show warning dialog
    const { action, skipEmbedded } = await showLibraryScanDialog();
    if (action === 'cancel') return;

    // Clear current selection
    selectedFiles = [];
    updateSelectionStatus();
    clearStatusTextAction();
    clearLibraryScanData();
    clearActiveLibraryScanState();

    // Show scanning status
    updateUnifiedStatus('Starting library scan...', true, 0);
    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) {
        cancelBtn.style.display = '';
        cancelBtn.onclick = cancelLibraryScan;
    }

    // Disable submit button during scan
    const submitBtn = document.getElementById('submitBtn');
    if (submitBtn) submitBtn.disabled = true;

    // Show loading state in directory list
    const directoryList = document.getElementById('directoryList');
    directoryList.innerHTML = '<div style="text-align:center; padding: var(--space-xl); color: var(--text-secondary);">Scanning library for missing subtitles...</div>';

    try {
        const response = await fetch('/api/library-scan', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skip_embedded: skipEmbedded, language: selectedSubtitleLanguage() })
        });

        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();
        libraryScanTaskId = data.task_id;
        libraryScanPollCount = 0;
        saveActiveLibraryScanState(libraryScanTaskId);

        // Start polling
        libraryScanPollInterval = setInterval(() => pollLibraryScanStatus(libraryScanTaskId), 2000);
        pollLibraryScanStatus(libraryScanTaskId);

    } catch (error) {
        console.error('Library scan error:', error);
        showToast('error', `Failed to start scan: ${error.message}`);
        updateUnifiedStatus('', false);
        clearActiveLibraryScanState();
        if (cancelBtn) cancelBtn.style.display = 'none';
        if (submitBtn) submitBtn.disabled = false;
        browseDirectories(currentPath);
    }
}

async function pollLibraryScanStatus(taskId) {
    try {
        libraryScanPollCount++;

        if (libraryScanPollCount > MAX_LIBRARY_SCAN_POLLS) {
            clearInterval(libraryScanPollInterval);
            updateUnifiedStatus('Scan still running. Click here to reconnect.', false);
            setStatusTextAction(() => reconnectLibraryScan(taskId));
            showToast('warning', 'Scan polling paused after 20 minutes. You can reconnect or cancel.');
            updateGearMenuScanState();
            return;
        }

        const response = await fetch(`/api/library-scan/status/${taskId}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();

        if (data.state === 'PROGRESS') {
            clearStatusTextAction();
            const pct = data.progress || 0;
            const phase = data.phase === 'embedded_scan' ? 'Checking embedded subtitles' :
                          data.phase === 'sidecar_scan' ? 'Checking sidecar files' :
                          'Collecting files';
            const progressText = data.total > 0
                ? `${phase}... ${data.scanned}/${data.total} files (${data.missing_so_far} missing)`
                : `${phase}... ${data.scanned} files found so far`;
            updateUnifiedStatus(
                progressText,
                true, pct
            );
        } else if (data.state === 'SUCCESS') {
            clearInterval(libraryScanPollInterval);
            clearActiveLibraryScanState();
            clearStatusTextAction();
            displayLibraryScanResults(data);
        } else if (data.state === 'CANCELLED' || data.state === 'REVOKED') {
            clearInterval(libraryScanPollInterval);
            clearActiveLibraryScanState();
            clearStatusTextAction();
            updateUnifiedStatus('Scan cancelled', false);
            showToast('info', 'Library scan cancelled');
            const cancelBtn = document.getElementById('cancelBtn');
            if (cancelBtn) {
                cancelBtn.style.display = 'none';
                cancelBtn.onclick = () => cancelJob();
            }
            const submitBtn = document.getElementById('submitBtn');
            if (submitBtn) submitBtn.disabled = false;
            libraryScanTaskId = null;
            browseDirectories(currentPath);
        } else if (data.state === 'FAILURE') {
            clearInterval(libraryScanPollInterval);
            clearActiveLibraryScanState();
            clearStatusTextAction();
            updateUnifiedStatus('Scan failed: ' + (data.error || 'Unknown error'), false);
            showToast('error', 'Library scan failed');
            const cancelBtn = document.getElementById('cancelBtn');
            if (cancelBtn) cancelBtn.style.display = 'none';
            const submitBtn = document.getElementById('submitBtn');
            if (submitBtn) submitBtn.disabled = false;
            browseDirectories(currentPath);
        } else if (data.state === 'PENDING') {
            updateUnifiedStatus('Scan queued...', true, 0);
        }

    } catch (error) {
        console.error('Library scan poll error:', error);
    }
}

function displayLibraryScanResults(data) {
    const cancelBtn = document.getElementById('cancelBtn');
    if (cancelBtn) {
        cancelBtn.style.display = 'none';
        cancelBtn.onclick = () => cancelJob(); // Reset to default
    }

    isLibraryScanView = true;
    clearActiveLibraryScanState();
    clearStatusTextAction();

    const totalMissing = data.total_missing || 0;
    const totalScanned = data.total_scanned || 0;
    const scanTime = data.scan_time_seconds || 0;
    const missingFiles = data.missing_files || [];

    // Save scan results to localStorage for persistence
    saveLibraryScanData(data);
    updateGearMenuScanState();

    updateUnifiedStatus(
        `Found ${totalMissing} files missing subtitles (scanned ${totalScanned} files in ${scanTime}s)`,
        false
    );

    // Render using the shared saved-scan renderer (fresh scan has no completed files)
    const scanData = loadLibraryScanData();
    displaySavedScanResults(scanData);
}

function exitLibraryScanView() {
    isLibraryScanView = false;
    libraryScanTaskId = null;
    selectedFiles = [];
    updateSelectionStatus();

    // Restore search bar and footer toolbar
    const searchContainer = document.querySelector('.search-container');
    if (searchContainer) searchContainer.style.display = '';
    const footerToolbar = document.querySelector('.browser-toolbar-footer');
    if (footerToolbar) footerToolbar.style.display = '';

    browseDirectories(currentPath);
}

async function cancelLibraryScan() {
    if (!libraryScanTaskId) return;

    try {
        await fetch(`/api/library-scan/${libraryScanTaskId}/cancel`, { method: 'POST' });
        clearInterval(libraryScanPollInterval);
        clearActiveLibraryScanState();
        clearStatusTextAction();
        showToast('info', 'Library scan cancelled');
        updateUnifiedStatus('Scan cancelled', false);

        const cancelBtn = document.getElementById('cancelBtn');
        if (cancelBtn) {
            cancelBtn.style.display = 'none';
            cancelBtn.onclick = () => cancelJob(); // Reset to default
        }

        const submitBtn = document.getElementById('submitBtn');
        if (submitBtn) submitBtn.disabled = false;

        libraryScanTaskId = null;
        browseDirectories(currentPath);
    } catch (error) {
        console.error('Cancel scan error:', error);
        showToast('error', 'Failed to cancel scan');
    }
}

/* ============================================
   LLM KEYTERM GENERATION
   ============================================ */

/**
 * Get the path of the currently selected video file
 */
function getCurrentVideoPath() {
    // Find the first checked file input
    const checkedFile = document.querySelector('.browser-file input[type="checkbox"]:checked');
    if (checkedFile) {
        return checkedFile.value;
    }
    return null;
}

/**
 * Update spinner text on the generate button while generation is in progress
 */
function updateSpinnerText(message) {
    const generateBtn = document.getElementById('generateKeytermsBtn');
    if (generateBtn && generateBtn.classList.contains('processing')) {
        generateBtn.innerHTML = '<span class="spinner-inline" aria-hidden="true"></span>' + escapeHtml(message);
    }
}

/**
 * Show a message to the user (uses existing showToast)
 */
function showMessage(message, type = 'info', options = {}) {
    return showToast(type, message, options);
}

/**
 * Show spinner with message (disables the generate button and shows an inline spinner)
 */
function showSpinner(message) {
    const generateBtn = document.getElementById('generateKeytermsBtn');
    if (generateBtn) {
        generateBtn.disabled = true;
        generateBtn.classList.add('processing');
        generateBtn.classList.remove('completed');
        // Show inline spinner + message text
        generateBtn.innerHTML = '<span class="spinner-inline" aria-hidden="true"></span>' + escapeHtml(message);
    }
}

/**
 * Hide spinner — restores generate button to default state
 */
function hideSpinner() {
    const generateBtn = document.getElementById('generateKeytermsBtn');
    if (generateBtn) {
        generateBtn.disabled = false;
        generateBtn.classList.remove('processing');
        generateBtn.textContent = 'Generate Keyterms';
    }
}

/**
 * Update the keyterm cost estimate display
 */
async function updateKeytermCostEstimate() {
    const costElement = document.getElementById('keytermCostEstimate');

    if (!costElement) {
        console.error('keytermCostEstimate element not found');
        return;
    }

    // Get the current video path
    const videoPath = getCurrentVideoPath();

    if (!videoPath) {
        costElement.textContent = 'Est. cost: $0.00';
        costElement.style.color = 'var(--text-tertiary)';
        return;
    }

    const { provider, model, ollama_host } = keytermProviderModel();
    if (provider === 'ollama') {
        // Local generation is always $0; no estimate round-trip needed
        costElement.textContent = model ? 'Free · runs on your Ollama server' : 'Pick an Ollama model';
        costElement.style.color = 'var(--text-tertiary)';
        return;
    }

    try {
        costElement.textContent = 'Calculating...';
        costElement.style.color = 'var(--text-tertiary)';
        const estimate = await fetchCostEstimate(videoPath, provider, model, ollama_host);
        costElement.textContent = `Est. cost: $${estimate.estimated_cost.toFixed(4)}`;
        costElement.style.color = 'var(--text-secondary)';
    } catch (error) {
        console.error('Failed to estimate cost:', error);
        costElement.textContent = 'Unable to estimate cost';
        costElement.style.color = 'var(--text-tertiary)';
    }
}

/**
 * Fetch cost estimate for keyterm generation
 */
async function fetchCostEstimate(videoPath, provider, model, ollamaHost = null) {
    const response = await fetch('/api/keyterms/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            video_path: videoPath,
            provider: provider,
            model: model,
            ollama_host: ollamaHost,
            estimate_only: true
        })
    });
    
    if (!response.ok) {
        throw new Error('Cost estimation failed');
    }
    
    return await response.json();
}

/**
 * Poll generation status
 */
async function pollGenerationStatus(taskId, provider = '') {
    let pollCount = 0;
    // 90 polls × 2s = 3 minutes for cloud; local CPU models get OLLAMA_TIMEOUT
    // (600s by default) plus queue headroom
    const maxPolls = provider === 'ollama' ? 330 : 90;
    const interval = setInterval(async () => {
        pollCount++;
        try {
            const response = await fetch(`/api/keyterms/generate/status/${taskId}`);
            const data = await response.json();

            // Handle HTTP errors or missing state (corrupted task)
            if (!response.ok || (!data.state && data.error)) {
                clearInterval(interval);
                hideSpinner();
                if (generatingToast) {
                    const _gt = generatingToast;
                    generatingToast = null;
                    _gt.classList.remove('show');
                    setTimeout(() => _gt.remove(), 300);
                }
                showMessage(`❌ Generation failed: ${data.error || 'Unknown server error'}`, 'error');
                return;
            }

            // Timeout guard — stop polling after maxPolls
            if (pollCount >= maxPolls) {
                clearInterval(interval);
                hideSpinner();
                if (generatingToast) {
                    const _gt = generatingToast;
                    generatingToast = null;
                    _gt.classList.remove('show');
                    setTimeout(() => _gt.remove(), 300);
                }
                showMessage('❌ Generation timed out after 3 minutes', 'error');
                return;
            }

            if (data.state === 'SUCCESS') {
                clearInterval(interval);

                // Show completed state
                const generateBtn = document.getElementById('generateKeytermsBtn');
                if (generateBtn) {
                    generateBtn.classList.remove('processing');
                    generateBtn.classList.add('completed');
                    generateBtn.disabled = false; // Enable to show full green color
                    generateBtn.textContent = 'Done!';
                }

                // Remove the generating toast
                if (generatingToast) {
                    const _gt = generatingToast;
                    generatingToast = null;
                    _gt.classList.remove('show');
                    setTimeout(() => _gt.remove(), 300);
                }

                // Populate keyterms field
                const keytermsInput = document.getElementById('keyTerms');

                // Set flag to prevent input listener from resetting label
                if (keytermsInput._setAutoLoading) {
                    keytermsInput._setAutoLoading(true);
                }

                keytermsInput.value = data.keyterms.join(', ');

                // Reset flag after a brief delay
                setTimeout(() => {
                    if (keytermsInput._setAutoLoading) {
                        keytermsInput._setAutoLoading(false);
                    }
                }, 100);

                // Update label to show generated count
                const keyTermsLabel = document.querySelector('label[for="keyTerms"]');
                if (keyTermsLabel) {
                    keyTermsLabel.textContent = `KEYTERMS (${data.keyterm_count} generated)`;
                    keyTermsLabel.style.color = 'var(--color-green)';
                    keyTermsLabel.setAttribute('data-original-text', 'KEYTERMS');
                }

                // Show success message with cost
                showMessage(
                    `✅ Generated ${data.keyterm_count} keyterms • Cost: ${formatUsd(data.actual_cost)} • Tokens: ${data.token_count}`,
                    'success'
                );

                // Reset button after 10 seconds
                setTimeout(() => {
                    if (generateBtn) {
                        generateBtn.classList.remove('completed');
                        generateBtn.disabled = false;
                        updateGenerateKeytermButtonState();
                    }
                }, 10000);
            } else if (data.state === 'FAILURE') {
                clearInterval(interval);
                hideSpinner();
                
                // Remove the generating toast
                if (generatingToast) {
                    const _gt = generatingToast;
                    generatingToast = null;
                    _gt.classList.remove('show');
                    setTimeout(() => _gt.remove(), 300);
                }

                showMessage(`❌ Generation failed: ${data.error}`, 'error');
            } else if (data.state === 'PROGRESS') {
                // Update spinner text with progress
                updateSpinnerText(`Generating keyterms: ${data.stage}...`);
            }
            // Continue polling if PENDING
        } catch (error) {
            clearInterval(interval);
            hideSpinner();
            
            // Remove the generating toast
            if (generatingToast) {
                const _gt = generatingToast;
                generatingToast = null;
                _gt.classList.remove('show');
                setTimeout(() => _gt.remove(), 300);
            }

            showMessage(`❌ Error: ${error.message}`, 'error');
        }
    }, 2000); // Poll every 2 seconds
}

/**
 * Check if API keys are configured for LLM providers
 */
async function checkApiKeyStatus() {
    const statusIndicator = document.getElementById('apiKeyStatus');
    const provider = document.getElementById('llmProvider').value;
    const generateBtn = document.getElementById('generateKeytermsBtn');
    
    if (!statusIndicator) return;
    
    // Show checking state
    statusIndicator.className = 'api-key-status checking';
    statusIndicator.setAttribute('data-status', 'Checking API key...');
    
    try {
        const response = await fetch('/api/config');
        const config = await response.json();
        
        // Check if the selected provider has an API key
        let hasKey = false;
        let statusMessage = '';
        
        if (provider === 'anthropic') {
            hasKey = config.anthropic_api_key_configured || false;
            statusMessage = hasKey ? 'Anthropic API key configured' : 'Anthropic API key missing';
        } else if (provider === 'openai') {
            hasKey = config.openai_api_key_configured || false;
            statusMessage = hasKey ? 'OpenAI API key configured' : 'OpenAI API key missing';
        } else if (provider === 'google') {
            hasKey = config.google_api_key_configured || false;
            statusMessage = hasKey ? 'Gemini API key configured' : 'Gemini API key missing';
        } else if (provider === 'ollama') {
            // No key: Ollama just needs a host (OLLAMA_HOST or the host field)
            hasKey = Boolean(config.ollama_configured || keytermOllama?.host());
            statusMessage = hasKey ? 'Ollama host configured' : 'Ollama host not set';
        }

        const notice = document.getElementById('providerKeyNotice');
        // Update indicator
        if (hasKey) {
            statusIndicator.className = 'api-key-status configured';
            statusIndicator.setAttribute('data-status', statusMessage);
            statusIndicator.setAttribute('aria-label', statusMessage);
            if (generateBtn) {
                generateBtn.disabled = false;
                generateBtn.style.display = 'inline-flex';
            }
            if (notice) notice.style.display = 'none';
        } else {
            statusIndicator.className = 'api-key-status missing';
            statusIndicator.setAttribute('data-status', statusMessage);
            statusIndicator.setAttribute('aria-label', statusMessage);
            if (generateBtn) {
                generateBtn.disabled = true;
                generateBtn.style.display = 'none';
            }
            if (notice) {
                notice.textContent = provider === 'ollama'
                    ? 'Set OLLAMA_HOST in .env (or enter a host below) to use a local model.'
                    : statusMessage + '. Configure the API key in your .env file.';
                notice.style.display = 'block';
            }
        }
    } catch (error) {
        console.error('Failed to check API key status:', error);
        statusIndicator.className = 'api-key-status missing';
        statusIndicator.setAttribute('data-status', 'Unable to check API key status');
        statusIndicator.setAttribute('aria-label', 'Unable to check API key status');
        if (generateBtn) {
            generateBtn.disabled = true;
            generateBtn.style.display = 'none';
        }
    }
}

/**
 * Update the Generate Keyterms button state based on whether keyterms exist
 */
function updateGenerateKeytermButtonState() {
    const generateBtn = document.getElementById('generateKeytermsBtn');
    const keytermsInput = document.getElementById('keyTerms');
    const languageSelect = document.getElementById('language');

    if (!generateBtn || !keytermsInput) return;

    // Check language availability — keyterms disabled for multi-language only
    const selectedLanguage = languageSelect?.value || 'en';
    const isMultiLanguage = selectedLanguage === 'multi';
    const keytermAvailable = !isMultiLanguage;

    // Remove all state classes
    generateBtn.classList.remove('btn-green', 'btn-blue', 'btn-orange');

    if (!keytermAvailable) {
        generateBtn.disabled = true;
        generateBtn.textContent = 'Generate Keyterms';
    } else {
        generateBtn.disabled = false;
        generateBtn.classList.add('btn-blue');
        generateBtn.textContent = 'Generate Keyterms';
    }
}

// Keyterm overwrite dialog — returns Promise resolving to 'replace', 'merge', or 'cancel'
function showKeytermOverwriteDialog(keytermCount) {
    return new Promise(resolve => {
        const overlay = document.createElement('div');
        overlay.className = 'dialog-overlay';
        overlay.innerHTML = `
            <div class="dialog-box">
                <div class="dialog-title">Existing Keyterms</div>
                <div class="dialog-message">
                    ${keytermCount} existing keyterm${keytermCount === 1 ? '' : 's'} will be affected.
                </div>
                <div class="dialog-actions">
                    <button class="btn-primary" data-action="replace">Replace All</button>
                    <button class="btn-secondary" data-action="merge">Merge</button>
                    <button class="btn-link" data-action="cancel">Cancel</button>
                </div>
            </div>
        `;

        function cleanup(action) {
            overlay.classList.remove('show');
            setTimeout(() => overlay.remove(), 200);
            resolve(action);
        }

        // Backdrop click = cancel
        overlay.addEventListener('click', (e) => {
            if (e.target === overlay) cleanup('cancel');
        });

        // Button clicks
        overlay.querySelectorAll('[data-action]').forEach(btn => {
            btn.addEventListener('click', () => cleanup(btn.dataset.action));
        });

        document.body.appendChild(overlay);
        requestAnimationFrame(() => overlay.classList.add('show'));
    });
}

/**
 * Handle Generate Keyterms button click
 */
async function handleGenerateKeyterms() {
    const videoPath = getCurrentVideoPath();
    if (!videoPath) {
        showMessage('Please select a video file first', 'error');
        return;
    }

    const providerEl = document.getElementById('llmProvider');
    const modelEl = document.getElementById('llmModel');
    if (!providerEl || !modelEl) {
        showMessage('Provider or model selector not found', 'error');
        return;
    }

    const { provider, model, ollama_host } = keytermProviderModel();
    if (provider === 'ollama' && !model) {
        showMessage('Pick an installed Ollama model (or type a model name) first', 'error');
        return;
    }

    // Validate that the selected provider has a configured API key
    const providerKeyMap = {
        anthropic: 'anthropic_api_key_configured',
        openai: 'openai_api_key_configured',
        google: 'google_api_key_configured'
    };
    try {
        const configResp = await fetch('/api/config');
        if (configResp.ok) {
            const config = await configResp.json();
            const keyField = providerKeyMap[provider];
            if (keyField && !config[keyField]) {
                const providerNames = { anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google (Gemini)' };
                showMessage(`${providerNames[provider] || provider} API key is not configured. Add it to your .env file.`, 'error');
                return;
            }
        }
    } catch (_e) {
        // Config check failed — allow through (server will return the real error)
    }
    const keytermsInput = document.getElementById('keyTerms');
    const hasKeyterms = keytermsInput?.value.trim().length > 0;

    let preserveExisting = false;

    // If keyterms exist, show overwrite dialog
    if (hasKeyterms) {
        const keytermCount = keytermsInput.value.split(',').filter(k => k.trim().length > 0).length;
        const action = await showKeytermOverwriteDialog(keytermCount);

        if (action === 'cancel') return;
        preserveExisting = (action === 'merge');
    }

    try {
        // Start generation immediately - show persistent toast
        showSpinner('Processing');
        generatingToast = showMessage('Processing', 'info', { persist: true });

        const response = await fetch('/api/keyterms/generate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                video_path: videoPath,
                provider: provider,
                model: model,
                ollama_host: ollama_host,
                preserve_existing: preserveExisting
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || 'Generation failed');
        }

        // Poll for completion
        pollGenerationStatus(data.task_id, provider);

    } catch (error) {
        hideSpinner();

        // Remove the generating toast
        if (generatingToast) {
            const _gt = generatingToast;
            generatingToast = null;
            _gt.classList.remove('show');
            setTimeout(() => _gt.remove(), 300);
        }

        showMessage(`❌ Error: ${error.message}`, 'error');
    }
}
