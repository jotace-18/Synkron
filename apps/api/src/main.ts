import { ConsoleLogger } from '@nestjs/common';
import { AppModule } from './app.module';
import { InternalAuthModule } from './internals/internal-auth.module';
import { NestFactory } from '@nestjs/core';
import { configureApiDocs } from './docs/configure-api-docs';
import { configureApp } from './configure-app';

const logger = new ConsoleLogger('API', { json: true });

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { logger });
  configureApp(app);
  configureApiDocs(app);
  app.enableShutdownHooks();

  const internalApp = await NestFactory.create(InternalAuthModule, { logger });
  configureApp(internalApp);
  internalApp.enableShutdownHooks();

  await internalApp.listen(3003, '0.0.0.0');
  await app.listen(process.env.PORT ?? 3000);
}
bootstrap().catch(() => {
  logger.error('No se pudo iniciar la API');
  process.exit(1);
});
