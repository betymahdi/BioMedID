# Règles communes à E1, E2, E3, E4

1. Un même patient possède un même `patient_id` pseudonyme pour les deux modalités. Ne pas utiliser le nom du patient comme clé de scores.
2. Une recherche biométrique utilise un même `case_id` et un même `gallery_id`. E3 refuse les lots multimodaux dont les identités divergent.
3. Ne jamais présenter les données de simulation comme une mesure réelle de fusion.
4. Les gabarits FaceNet sont des **données biométriques sensibles**, même sous forme de vecteurs de 512 nombres.
5. L'API doit contrôler l'authentification, le rôle et l'autorisation médicale avant toute recherche ; une proposition biométrique reste `unconfirmed`.
6. Le navigateur ne reçoit ni photo brute de référence, ni vecteur facial, ni gabarit d'empreinte, ni galerie complète.
7. Si une modalité manque, l'indiquer explicitement ; si la recherche est non concluante, ne pas forcer une identification.
8. Validation/étalonnage et test restent séparés ; ne pas régler les seuils sur les résultats finaux.
9. Les noms exacts et signatures doivent être vérifiés dans **la dernière version du dépôt E3**. Aucun code des collègues n'a été validé à ce jour.
