import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type FeaturePage = Schemas['FeaturePageModel']
export type FeatureOverview = Schemas['FeatureOverviewModel']
export type FeatureNews = Schemas['FeatureNewsModel']
export type FeatureNewsEntry = Schemas['FeatureNewsEntryModel']
export type FeaturePageSummary = Schemas['FeaturePageSummaryModel']
export type FeatureCard = Schemas['FeatureCapabilityCardModel']
export type FeatureTheme = Schemas['FeatureThemeModel']
export type FeatureAvailability = Schemas['FeatureAvailability']
export type FeaturePageBlock = FeaturePage['sections'][number]['blocks'][number]
