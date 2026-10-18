
import { Component, Input, ChangeDetectionStrategy } from '@angular/core';

@Component({
  selector: 'app-gestion-progress',
  imports: [],
  templateUrl: './gestion-progress.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './gestion-progress.component.scss',
})
export class GestionProgressComponent {
  @Input() label = '';
  @Input() percent = 0;
  @Input() done = false;
  @Input() detail: string | null = null;
}
