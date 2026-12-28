import { ConsoleLogger } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
import { configureApp } from './configure-app';
import { configureApiDocs } from './docs/configure-api-docs';

const logger = new ConsoleLogger('Automation', { json: true });

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { logger });

  configureApp(app);
  configureApiDocs(app);
  app.enableShutdownHooks();

  await app.listen(process.env.PORT ?? 3000);
}

bootstrap().catch(() => {
  logger.error('No se pudo iniciar Automation');
  process.exitCode = 1;
});
