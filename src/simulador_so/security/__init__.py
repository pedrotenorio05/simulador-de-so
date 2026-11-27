"""Segurança e proteção: identidade, autenticação, permissões, criptografia e
auditoria.

Tudo aqui é simulado. Os mecanismos seguem boas práticas (PBKDF2 com salt,
comparação em tempo constante, AES-GCM), mas o simulador não oferece a
segurança de um sistema operacional real: o estado vive em memória, sem
isolamento de processos nem proteção contra quem controla o próprio Python.
"""
