# My Football Career Sim — Media

Repositório público das mídias oficiais do MFCS. Não contém código-fonte do jogo.

## Organização

- releases/<versão>/carousel/ — artes de atualização em PNG 1080×1350.
- careers/<id>/carousel/ — carrosséis de carreiras fictícias.
- Cada conjunto inclui manifest.json, com ID, canal, legenda exclusiva, assets ordenados e textos alternativos. Use approved: true somente para conteúdo autorizado; publishMode: addToQueue (fila) ou shareNow (imediato).

## Automação

O workflow envia os PNGs originais diretamente para a API oficial do Buffer e cria um post após validar as imagens e consultar publicações existentes. Configure BUFFER_API_KEY apenas em Actions secrets, com account:read, posts:read/write e assets:read/write. Nunca coloque a chave em arquivos, manifestos ou logs. O canal permitido é @zpower.oficial (Instagram).

O script scripts/publish_buffer.py aceita --manifest <caminho> --dry-run para validação sem credenciais nem publicação. Cada manifesto aprovado deve ter uma legenda única; se houver uma postagem com a mesma legenda, o script não cria outra. Se a criação der resposta incerta ou erro, confira o Buffer antes de repetir. Um ID retornado significa que o Buffer aceitou o post, não confirma entrega no Instagram.

Referências: https://developers.buffer.com/guides/hosting-media.html e https://developers.buffer.com/examples/create-image-post.html.

Geração das artes futuras: o produtor de conteúdo deve gravar os PNGs e o manifesto no repositório em um mesmo commit. A integração do gerador de carreiras do jogo será um trabalho separado. Este repositório recebe apenas materiais públicos, nunca saves privados ou credenciais.
