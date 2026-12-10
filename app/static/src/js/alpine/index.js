import Alpine from 'https://cdn.jsdelivr.net/npm/alpinejs@3.17.4/dist/module.esm.js';
import itemEditor from './components/item-editor.js';
import collapseSection from './components/collapse-section.js';
import pointcrawl from './components/pointcrawl.js';
import partyMap from './components/party-map.js';
import materialTree from './components/material-tree.js';
import campaignModal from './components/campaign-modal.js';
import newCampaign from './components/new-campaign.js';
import { contentDraft, revealContent } from './components/content-draft.js';
import mobileMenu from './components/mobile-menu.js';
import richText from './components/rich-text.js';
import articleImage from './components/article-image.js';
import { richContentHTML, inlineContentHTML } from '../rich-content.js';
import { pinSummary } from '../maps/pin_summary.js';

// Register every component before starting Alpine, including those in HTMX fragments.
Alpine.data('itemEditor', itemEditor);
Alpine.data('collapseSection', collapseSection);
Alpine.data('mobileMenu', mobileMenu);
Alpine.data('pointcrawl', pointcrawl);
Alpine.data('partyMap', partyMap);
Alpine.data('materialTree', materialTree);
Alpine.data('campaignModal', campaignModal);
Alpine.data('newCampaign', newCampaign);
Alpine.data('contentDraft', contentDraft);
Alpine.data('revealContent', revealContent);
Alpine.data('richText', richText);
Alpine.data('articleImage', articleImage);
Alpine.magic('richHTML', () => richContentHTML);
Alpine.magic('markdownInline', () => inlineContentHTML);
Alpine.magic('pinSummary', () => pinSummary); // An article's pin beside a map shows its summary (#611).

window.Alpine = Alpine;
Alpine.start();
