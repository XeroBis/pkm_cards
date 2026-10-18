
import { Component, OnInit, inject, ChangeDetectionStrategy } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { environment } from '../environments/environment';
import { ToastComponent } from './components/shared/toast/toast.component';
import { UsersService } from './services/users.service';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, ToastComponent, TranslatePipe],
  templateUrl: './app.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './app.component.scss',
})
export class AppComponent implements OnInit {
  title = 'Pokemon Card Collection';
  navOpen = false;
  openMenu: 'play' | 'track' | 'tools' | 'manage' | null = null;
  appsUrl = `${environment.authServiceUrl}/`;

  /** The public /shared/:token route has no login session and no
   * navigation to the rest of the app (see documentation/features.md's
   * "Share a set") -- the header/nav is hidden there instead of showing
   * links a logged-out visitor can't use. */
  isSharedRoute = window.location.pathname.startsWith('/shared/');

  // Gates the Catalog nav link -- unlike Gestion (a mix of admin and
  // per-user sections), the Catalog Management page is entirely admin-only.
  isAdmin = false;

  private readonly translate = inject(TranslateService);
  private readonly usersService = inject(UsersService);

  /** Mirrors auth-service's stored language the same way pseudo is mirrored
   * elsewhere -- read-only here, edited only at auth-service's home page.
   * `/users/me` works even with requireAuth off (backend falls back to
   * DEV_USER_LANGUAGE), so this call isn't gated on environment.requireAuth.
   * Skipped on the public shared route, which has no session to read. */
  ngOnInit(): void {
    this.translate.use('en');
    if (this.isSharedRoute) {
      return;
    }
    this.usersService.me().subscribe({
      next: (user) => {
        if (user.language) {
          this.translate.use(user.language);
        }
        this.isAdmin = user.is_admin;
      },
      error: () => {},
    });
  }

  toggleNav(): void {
    this.navOpen = !this.navOpen;
    if (!this.navOpen) {
      this.openMenu = null;
    }
  }

  closeNav(): void {
    this.navOpen = false;
    this.openMenu = null;
  }

  toggleMenu(menu: 'play' | 'track' | 'tools' | 'manage'): void {
    this.openMenu = this.openMenu === menu ? null : menu;
  }
}
