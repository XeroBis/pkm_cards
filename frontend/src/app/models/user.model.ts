export interface User {
  id: number;
  email: string;
  pseudo: string | null;
  language: string | null;
  is_admin: boolean;
  created_at: string;
}
