import { VariantType } from '../models/card.model';
import { environment } from '../../environments/environment';

/** Original Pokécardex badges, cached by the variant-symbol refresh step. */
export function variantIconUrl(variant: VariantType): string {
  const extension = variant === 'standard' || variant === 'reverse' ? 'svg' : 'png';
  return `${environment.apiUrl}/public/variant-icons/${variant}.${extension}`;
}
